from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtGui import QColor, QFont, QFontDatabase

from arelis.paths import cache_dir, ensure
from arelis.ui import theme_tokens as _tokens
from arelis.ui.motion import motion_enabled
from arelis.ui.theme_qss import dock_tab_bar_qss, stylesheet
from arelis.ui.theme_tokens import (
    BLOOM,
    COLORS,
    DEFAULT_THEME,
    FILAMENT,
    FONT_PX,
    FONTS,
    GLASS,
    HAIRLINE,
    METRICS,
    MOTION,
    PLATE,
    SHELL,
    SPACE,
    THEME_CHOICES,
    THEME_IDS,
    TYPE,
    active_theme,
    control_pad_y,
    resolve_theme_id,
    space_allowed,
    space_box,
    theme_from_config,
)

__all__ = [
    "BLOOM",
    "COLORS",
    "DEFAULT_THEME",
    "FILAMENT",
    "FONTS",
    "FONT_PX",
    "GLASS",
    "HAIRLINE",
    "METRICS",
    "MOTION",
    "PLATE",
    "SHELL",
    "SPACE",
    "THEME_CHOICES",
    "THEME_IDS",
    "TYPE",
    "active_theme",
    "app_font",
    "apply_theme",
    "color",
    "control_pad_y",
    "dock_tab_bar_qss",
    "install_stylesheet",
    "load_fonts",
    "motion_enabled",
    "polish_combo_popup",
    "qt_font_directory",
    "resolve_theme_id",
    "space_allowed",
    "space_box",
    "stylesheet",
    "theme_from_config",
]

log = logging.getLogger(__name__)


def apply_theme(theme_id: str | None) -> str:
    """Install a palette into the live token dicts. Painters that call
    color() / COLORS / FILAMENT / GLASS / PLATE follow without a rewrite.
    """
    resolved = resolve_theme_id(theme_id)
    _tokens._install_palette(resolved)
    _tokens._ACTIVE_THEME = resolved
    from arelis.tools.policy import set_confirm_mode

    set_confirm_mode("voice" if resolved == "filament" else "card")
    return resolved


_FONT_DIR = Path(__file__).resolve().parent / "fonts"
_REGISTERED_FONTS: dict[tuple[str, str], str] = {}


def qt_font_directory() -> Path:
    """An existing, empty directory to point QT_QPA_FONTDIR at.

    Qt's basic font database -- the one behind the offscreen and minimal platform
    plugins, which is how the test suite runs -- warns when the directory it is
    told to scan does not exist. The typefaces this application uses are
    registered from the package with addApplicationFont in load_fonts() below, so
    nothing needs to be found by scanning: the directory has to exist and it has
    to be empty, and that is the whole requirement.

    It is here rather than inline at the call site because of where it used to
    point. It was ``Path(__file__).resolve().parents[1] / "_qt_fonts"`` -- inside
    the package -- which works in a checkout, is silently created on every launch,
    and once installed is a directory a standard user may not write to and an
    update deletes. The mkdir was unguarded and ran before the QApplication
    existed, so the failure would have been a program that never drew a window.
    """
    return ensure(cache_dir() / "qt-fonts")


def _register_font(filename: str) -> str | None:
    key = (str(_FONT_DIR), filename)
    cached = _REGISTERED_FONTS.get(key)
    if cached is not None:
        return cached
    path = _FONT_DIR / filename
    if not path.is_file():
        return None
    font_id = QFontDatabase.addApplicationFont(str(path))
    if font_id < 0:
        return None
    names = QFontDatabase.applicationFontFamilies(font_id)
    if not names:
        return None
    _REGISTERED_FONTS[key] = names[0]
    return names[0]


def load_fonts() -> dict[str, str]:
    families = {
        "display": "Segoe UI",
        "body": "Segoe UI",
        "mono": "Consolas",
    }
    # Zen Kaku is the desk face (Light 300 through Bold 700). Space Mono is
    # the readout. Extra weights are registered even though they share a
    # family name, or Qt faux-bolds the one file it was given. IBM Plex
    # fills a role only when the desk file for that role did not load.
    roles = [
        ("ZenKakuGothicNew-Regular.ttf", "body"),
        ("ZenKakuGothicNew-Light.ttf", "display"),
        ("SpaceMono-Regular.ttf", "mono"),
    ]
    weights = (
        "ZenKakuGothicNew-Medium.ttf",
        "ZenKakuGothicNew-Bold.ttf",
        "SpaceMono-Bold.ttf",
    )
    fallback = [
        ("IBMPlexSans-Regular.ttf", "body"),
        ("IBMPlexSans-SemiBold.ttf", "display"),
        ("IBMPlexMono-Regular.ttf", "mono"),
    ]
    filled: set[str] = set()
    missing_required: list[str] = []
    for filename, key in roles:
        name = _register_font(filename)
        if not name or key in filled:
            continue
        families[key] = name
        filled.add(key)
        if key == "body" and "display" not in filled:
            families["display"] = name
    for filename in weights:
        _register_font(filename)
    for filename, key in fallback:
        # Register even when the desk face already filled the role. Chat math
        # falls back to IBM Plex for Greek, which Zen Kaku does not contain.
        name = _register_font(filename)
        if key in filled:
            continue
        if not name:
            missing_required.append(filename)
            continue
        families[key] = name
        filled.add(key)
        if key == "body" and "display" not in filled:
            families["display"] = name
    if missing_required and "body" not in filled:
        log.warning(
            "UI fonts missing or unloadable under %s (%s); falling back to system type.",
            _FONT_DIR,
            ", ".join(missing_required),
        )
    FONTS["display"] = (
        f'"{families["display"]}", "IBM Plex Sans", "Segoe UI Semibold", "Segoe UI", sans-serif'
    )
    FONTS["body"] = f'"{families["body"]}", "IBM Plex Sans", "Segoe UI", sans-serif'
    FONTS["mono"] = (
        f'"{families["mono"]}", "IBM Plex Mono", "Cascadia Mono", "Consolas", monospace'
    )
    return families


def app_font(families: dict[str, str] | None = None) -> QFont:
    """The application font, sized in the same unit the stylesheet uses.

    Point size and the stylesheet's pixel size are two different rulers and
    they disagreed: 10pt is 13.33px at the logical DPI Qt normalises to, while
    every rule below says 13px. Widgets that a rule happens to reach were a
    third of a pixel smaller than widgets it does not, which is invisible until
    a fractional scale factor rounds the two apart.

    The family is the face of the current language (``FONTS["body"]``), the
    same stack the sheet used to name in every rule. The sheet names no face
    of its own, so a language change only resets this font and leaves the app
    sheet as it is.
    """
    font = QFont()
    # Plex covers Greek the desk face drops. Segoe is the Windows floor.
    font.setFamilies(font_stack(FONTS["body"]))
    font.setPixelSize(FONT_PX)
    return font


def font_stack(stack: str) -> list[str]:
    """A CSS family list as Qt's sheet parser reads it, quotes off."""
    return [part.strip().strip('"').strip("'") for part in stack.split(",") if part.strip()]


def color(name: str) -> QColor:
    value = COLORS.get(name, "#FFFFFF")
    if value.startswith("rgb"):
        inner = value[value.find("(") + 1 : value.find(")")]
        parts = [int(p.strip()) for p in inner.split(",")]
        return QColor(*parts)
    return QColor(value)


def polish_combo_popup(combo, *, compact: bool = False) -> None:
    """Fill the combo popup plate. Windows leaves a black gutter otherwise.

    The item view is styled; the native container and the reserved scrollbar
    lane are not. Transparent global scrollbars then show the unstyled frame
    a black strip down the right of *fast* / *research*. Same fill as QMenu.
    Two-item lists do not get a scrollbar.
    """
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QPalette
    from PySide6.QtWidgets import QFrame

    view = combo.view()
    if view is None:
        return
    view.setObjectName("ComboPopupView")
    view.setFrameShape(QFrame.Shape.NoFrame)
    view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    if compact:
        view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    view.setAutoFillBackground(True)
    view.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    view.setAlternatingRowColors(False)
    fill = QColor(COLORS["menu_fill"])
    pal = view.palette()
    pal.setColor(QPalette.ColorRole.Base, fill)
    pal.setColor(QPalette.ColorRole.Window, fill)
    pal.setColor(QPalette.ColorRole.AlternateBase, fill)
    pal.setColor(QPalette.ColorRole.Highlight, QColor(COLORS["hover_strong"]))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor(COLORS["text"]))
    view.setPalette(pal)
    parent = view.parentWidget()
    if parent is not None:
        parent.setObjectName("ComboPopup")
        parent.setAutoFillBackground(True)
        parent.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        parent.setPalette(pal)
        if hasattr(parent, "setFrameShape"):
            parent.setFrameShape(QFrame.Shape.NoFrame)


def app_sheet() -> str:
    """The app-level sheet: structure plus the hub's gated colour rules.

    The same text in every room, so a room switch never re-matches the app.
    """
    return _app_sheet_cached(stylesheet(), active_theme())


def _app_sheet_cached(current: str, room: str) -> str:
    from arelis.ui.theme_layers import hub_rules, split_sheet

    global _APP_SHEET
    structural = split_sheet(current)[0]
    if _APP_SHEET is None or _APP_SHEET[0] != structural:
        # Keyed on the structure, which a font or language change rewrites.
        colours = {}
        for tid in THEME_IDS:
            _tokens._install_palette(tid)
            colours[tid] = split_sheet(stylesheet())[1]
        _tokens._install_palette(room)
        _APP_SHEET = (structural, structural + "\n" + hub_rules(colours))
    return _APP_SHEET[1]


_APP_SHEET: tuple[str, str] | None = None


def install_stylesheet(window=None) -> None:
    """Put the current room on screen.

    The app sheet never changes after the first call. Colour goes on each
    visible root window; hidden ones take it when they are next shown, so a
    switch costs only what is on screen.
    """
    from PySide6.QtWidgets import QApplication

    from arelis.ui import theme_layers

    app = QApplication.instance()
    if app is None:
        if window is not None:
            window.setStyleSheet(stylesheet())
        return
    sheet = app_sheet()
    first = app.styleSheet() != sheet
    if first:
        app.setStyleSheet(sheet)
    if window is not None and window.styleSheet():
        window.setStyleSheet("")
    theme_layers.restyle(app, hidden=first)
