"""Filament plates: own windows, live opacity. Not layered per-pixel."""

from __future__ import annotations

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    QRect,
    QSize,
    Qt,
    QTimer,
)
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import (
    QLabel,
    QMenu,
    QSlider,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from arelis.config import merge_local_config
from arelis.ui.theme import SPACE, space_box

DEFAULT_OPACITY = 0.80
_MIN = 0.15
_MAX = 1.00
_SEED = (68, 52)
_TRAIL_MS = 180
_GROW_MS = 520
DEFAULT_SIZES: dict[str, tuple[int, int]] = {
    "files": (340, 280),
    "history": (300, 360),
    "chat": (380, 400),
    "days": (360, 412),
    "camera": (340, 280),
    "notify": (340, 280),
    "contacts": (320, 260),
    "reality": (420, 320),
}
# Qt's own "no maximum" (QWIDGETSIZE_MAX). A tile has no size cap: the user sizes it.
_WIDGET_SIZE_MAX = 16777215


def clamp_tile_size(name: str, width: int, height: int) -> tuple[int, int]:
    return max(240, int(width)), max(180, int(height))


def clamp_opacity(value: float) -> float:
    return max(_MIN, min(_MAX, float(value)))


def load_opacities(config: dict) -> dict[str, float]:
    raw = ((config.get("ui") or {}).get("filament_opacity") or {})
    if not isinstance(raw, dict):
        return {}
    out: dict[str, float] = {}
    for key, val in raw.items():
        try:
            out[str(key)] = clamp_opacity(float(val))
        except (TypeError, ValueError):
            continue
    return out


def apply_tile_opacity(widget: QWidget, value: float) -> None:
    widget.setWindowOpacity(clamp_opacity(value))


def hold_unseen_until_grow(widget: QWidget) -> None:
    """Filament: a tile about to be shown waits at opacity 0 until its grow places it.

    Showing it first (a dock's setVisible, notify's show) put it on screen at its last
    geometry and saved opacity. Anything that let a frame through before the grow hid it
    again (the camera starting, notify's poll and foreground claim) flashed it full size
    at its saved spot for a frame or two before it jumped to its node.
    """
    from arelis.ui.theme import active_theme

    if active_theme() == "filament" and widget.isHidden():
        widget.setWindowOpacity(0.0)


def add_opacity_action(
    menu: QMenu, widget: QWidget, name: str, store: dict[str, float]
) -> None:
    """Live slider. The plate updates as the thumb moves."""
    host = QWidget()
    lay = QVBoxLayout(host)
    lay.setContentsMargins(*space_box("inset", "gap"))
    lay.setSpacing(SPACE["gap"])
    label = QLabel("translucency")
    label.setObjectName("FilamentFloat")
    slider = QSlider(Qt.Orientation.Horizontal)
    slider.setRange(int(_MIN * 100), int(_MAX * 100))
    current = clamp_opacity(store.get(name, widget.windowOpacity() or DEFAULT_OPACITY))
    slider.setValue(round(current * 100))

    persist = QTimer(host)
    persist.setSingleShot(True)
    persist.setInterval(400)

    def _write() -> None:
        merge_local_config({"ui": {"filament_opacity": {name: store.get(name, current)}}})

    persist.timeout.connect(_write)

    def _slide(v: int) -> None:
        alpha = clamp_opacity(v / 100.0)
        store[name] = alpha
        apply_tile_opacity(widget, alpha)
        persist.start()

    slider.valueChanged.connect(_slide)
    lay.addWidget(label)
    lay.addWidget(slider)
    action = QWidgetAction(menu)
    action.setDefaultWidget(host)
    menu.addAction(action)


def popup_tile_opacity(widget: QWidget, name: str, store: dict[str, float]) -> None:
    """Right-click hatch: slide the plate's see-through in real time."""
    menu = QMenu(widget)
    menu.setObjectName("FilamentOpacityMenu")
    add_opacity_action(menu, widget, name, store)
    menu.exec(QCursor.pos())


def bind_tile_opacity(widget: QWidget, name: str, store: dict[str, float]) -> None:
    widget._filament_opacity_store = store
    widget._filament_opacity_name = name
    apply_tile_opacity(widget, store.get(name, DEFAULT_OPACITY))
    if getattr(widget, "_filament_opacity_bound", False):
        return
    widget._filament_opacity_bound = True
    widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    widget.customContextMenuRequested.connect(
        lambda _pos, w=widget, n=name: popup_tile_opacity(w, n, store)
    )


def load_tile_origins(config: dict) -> dict[str, tuple[int, int]]:
    raw = ((config.get("ui") or {}).get("filament_tile_pos") or {})
    if not isinstance(raw, dict):
        return {}
    out: dict[str, tuple[int, int]] = {}
    for key, val in raw.items():
        if not isinstance(val, dict):
            continue
        try:
            out[str(key)] = (int(val["x"]), int(val["y"]))
        except (TypeError, ValueError, KeyError):
            continue
    return out


def remember_tile_origin(
    widget: QWidget, name: str, store: dict[str, tuple[int, int]]
) -> None:
    geo = widget.frameGeometry()
    pos = (int(geo.x()), int(geo.y()))
    store[name] = pos
    merge_local_config({"ui": {"filament_tile_pos": {name: {"x": pos[0], "y": pos[1]}}}})


def origin_on_a_desk(x: int, y: int, width: int, height: int) -> bool:
    """True if any work area still touches this plate. Unplugged = forget."""
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        return False
    dest = QRect(int(x), int(y), max(1, int(width)), max(1, int(height)))
    for screen in app.screens():
        if screen.availableGeometry().intersects(dest):
            return True
    return False


def load_tile_sizes(config: dict) -> dict[str, tuple[int, int]]:
    raw = ((config.get("ui") or {}).get("filament_tile_size") or {})
    if not isinstance(raw, dict):
        return {}
    out: dict[str, tuple[int, int]] = {}
    for key, val in raw.items():
        if not isinstance(val, dict):
            continue
        try:
            size = clamp_tile_size(str(key), val.get("w", 0), val.get("h", 0))
        except (TypeError, ValueError):
            continue
        out[str(key)] = size
    return out


def tile_grow_rects(origin: QPoint, dest: QRect) -> tuple[QRect, QRect]:
    """Seed centred on the filament's end (the spawn origin), then the plate."""
    plate = QRect(dest.topLeft(), QSize(max(240, dest.width()), max(180, dest.height())))
    seed = QRect(0, 0, _SEED[0], _SEED[1])
    seed.moveCenter(QPoint(int(origin.x()), int(origin.y())))
    return seed, plate


def play_tile_grow(
    widget: QWidget,
    origin: QPoint,
    dest: QRect,
    *,
    opacity: float = DEFAULT_OPACITY,
    delay_ms: int | None = None,
) -> None:
    """Trail first, then the plate grows out of that end. Not a pop."""
    seed, dest = tile_grow_rects(origin, dest)
    prior = getattr(widget, "_filament_grow_group", None)
    if prior is not None:
        prior.stop()
    widget._filament_growing = True
    widget.setMinimumSize(_SEED[0], _SEED[1])
    widget.hide()
    widget.setGeometry(seed)
    apply_tile_opacity(widget, max(0.18, clamp_opacity(opacity) * 0.28))
    widget.show()
    widget.raise_()

    def _start() -> None:
        if widget.isHidden():
            widget._filament_growing = False
            return
        geo = QPropertyAnimation(widget, b"geometry", widget)
        geo.setDuration(_GROW_MS)
        geo.setEasingCurve(QEasingCurve.Type.OutCubic)
        geo.setStartValue(QRect(widget.geometry()))
        geo.setEndValue(dest)
        fade = QPropertyAnimation(widget, b"windowOpacity", widget)
        fade.setDuration(_GROW_MS)
        fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        fade.setStartValue(float(widget.windowOpacity()))
        fade.setEndValue(clamp_opacity(opacity))
        group = QParallelAnimationGroup(widget)
        group.addAnimation(geo)
        group.addAnimation(fade)

        def _done() -> None:
            widget._filament_growing = False
            widget.setMinimumSize(240, 180)
            widget.setGeometry(dest)
            # Where we put it is not a choice to save. Only a geometry the user
            # gives it differs from this and reaches config.local.yaml.
            widget._filament_placed_geo = QRect(widget.geometry())
            apply_tile_opacity(widget, opacity)

        group.finished.connect(_done)
        widget._filament_grow_group = group
        group.start()

    wait_ms = _TRAIL_MS if delay_ms is None else max(0, int(delay_ms))
    if wait_ms == 0:
        _start()
        return
    # Bound to the widget so a tile torn down mid-trail drops the timer.
    QTimer.singleShot(wait_ms, widget, _start)


def apply_tile_size(widget: QWidget, name: str, store: dict[str, tuple[int, int]]) -> None:
    width, height = store.get(name) or DEFAULT_SIZES.get(name, (320, 280))
    width, height = clamp_tile_size(name, width, height)
    widget.setMaximumSize(_WIDGET_SIZE_MAX, _WIDGET_SIZE_MAX)
    widget.resize(width, height)


def remember_tile_size(
    widget: QWidget, name: str, store: dict[str, tuple[int, int]]
) -> None:
    size = clamp_tile_size(name, widget.width(), widget.height())
    store[name] = size
    merge_local_config({"ui": {"filament_tile_size": {name: {"w": size[0], "h": size[1]}}}})


class _GeomRemember(QObject):
    def __init__(
        self,
        widget: QWidget,
        name: str,
        sizes: dict[str, tuple[int, int]],
        origins: dict[str, tuple[int, int]],
    ) -> None:
        super().__init__(widget)
        self._widget = widget
        self._name = name
        self._sizes = sizes
        self._origins = origins
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(400)
        self._timer.timeout.connect(self._write)

    def eventFilter(self, obj, event) -> bool:  # type: ignore[override]
        if obj is self._widget and event.type() in (
            QEvent.Type.Resize,
            QEvent.Type.Move,
        ):
            if getattr(self._widget, "_filament_growing", False):
                return False
            # Until a grow (or the user) has placed this tile, its size is the
            # constructor default (chat is 380x400). Writing that overwrote the
            # user's saved size in config.local.yaml.
            if getattr(self._widget, "_filament_placed_geo", None) is None:
                return False
            self._timer.start()
        return False

    def _write(self) -> None:
        from arelis.ui.theme import active_theme

        if active_theme() != "filament":
            return
        if getattr(self._widget, "_filament_growing", False):
            return
        placed = getattr(self._widget, "_filament_placed_geo", None)
        if placed is None:
            return
        if self._widget.geometry() == placed:
            return
        self._widget._filament_placed_geo = QRect(self._widget.geometry())
        remember_tile_size(self._widget, self._name, self._sizes)
        remember_tile_origin(self._widget, self._name, self._origins)


def bind_tile_size(
    widget: QWidget,
    name: str,
    store: dict[str, tuple[int, int]],
    origins: dict[str, tuple[int, int]] | None = None,
) -> None:
    if getattr(widget, "_filament_size_bound", False):
        return
    widget._filament_size_bound = True
    parked = origins if origins is not None else getattr(
        widget, "_filament_origin_store", {}
    )
    filt = _GeomRemember(widget, name, store, parked)
    widget.installEventFilter(filt)
    widget._filament_size_filter = filt
    widget._filament_origin_store = parked


def flush_tile_geom(widget: QWidget) -> None:
    """Write size and origin now. Close before the debounce would lose them."""
    filt = getattr(widget, "_filament_size_filter", None)
    if filt is None:
        return
    filt._timer.stop()
    filt._write()
