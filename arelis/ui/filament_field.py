"""Filament room field, coil, current, dust. Same light as the mockup.

Weather is idle (coil) at first rest, awake (unwrapped) once in use,
then listen / think / speak. The void is charcoal so the particles can
add. Punching a hole in the desk killed that light.

Invariants the next sitting will break if they "clean up":
- One opaque HWND. Never WA_TranslucentBackground on the desk.
- 1 / 2 / 3 are desk counts from the OS primary, not Windows monitor ids.
  2 is primary + right. Never steal the left desk to fake a pair.
  Three desks is the intended test layout; sodium stays the shipped face.
- Remask / chrome reshape on span and resize only. Not every atmosphere tick.
- dirty_rect must cover the idle ellipse apex, not just the unwrapped wave.
- CPU / RAM only. The GPU is reserved for Reality (Qt Quick 3D).
- Confirm on this face is voice. Sodium stays card.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable

from PySide6.QtCore import QPoint, QPointF, QRect
from PySide6.QtGui import QPainter, QRegion

from arelis.ui.filament_field_orbs import (
    _AETHER,
    _CORE,
    _DUST,
    _GOLD,
    _ICE,
    _ORB_CACHE,
    _REALITY_BEAD,
    _REALITY_HIT,
    _REALITY_INSET_X,
    _REALITY_INSET_Y,
    _REALITY_RINGS,
    _REALITY_RX,
    _REALITY_RY,
    _REALITY_TITLE_LIFT,
    _RESTACK_TICKS,
    _STRANDS,
    _VOID,
    _WEATHER,
    CAPTURE_CHAT_ENV,
    CROWN_DEG,
    FILAMENT_VOID,
    FLOATS,
    FREE_FLOATS,
    PROMPT_INSET_X,
    PROMPT_INSET_Y,
    RING_GROW_S,
    RING_WAIT_MAX_S,
    TITLE_FADE_S,
    Weather,
    _alog,
    _ease,
    _lit,
    _mix,
    _orb_key,
    _orb_stamp,
    _paint_orb_direct,
    _paint_soft_orb,
    _tone,
    clear_orb_stamps,
    warm_orb_stamps,
)
from arelis.ui.filament_field_paint import (
    paint_beads,
    paint_field,
    paint_hub_threads,
    paint_reality_orbit,
    paint_stem_lines,
    paint_stems,
    paint_tethers,
    paint_unported_field,
    tether_point,
)
from arelis.ui.filament_field_span import (
    _home_desk_index,
    _union_desks,
    attach_on_rect,
    choose_span_desks,
    chrome_band_on_glass,
    clamp_filament_span,
    filament_chosen_desks,
    filament_row_desks,
    filament_row_geometry,
    filament_span_geometry,
    filament_work_region,
    home_band_from_union,
    home_band_in_window,
)
from arelis.ui.filament_field_widgets import FilamentChatWindow, FilamentFloatBar, _fade

__all__ = [
    "CAPTURE_CHAT_ENV",
    "CROWN_DEG",
    "FILAMENT_VOID",
    "FLOATS",
    "FREE_FLOATS",
    "PROMPT_INSET_X",
    "PROMPT_INSET_Y",
    "RING_GROW_S",
    "RING_WAIT_MAX_S",
    "TITLE_FADE_S",
    "_AETHER",
    "_CORE",
    "_DUST",
    "_GOLD",
    "_ICE",
    "_ORB_CACHE",
    "_REALITY_BEAD",
    "_REALITY_HIT",
    "_REALITY_INSET_X",
    "_REALITY_INSET_Y",
    "_REALITY_RINGS",
    "_REALITY_RX",
    "_REALITY_RY",
    "_REALITY_TITLE_LIFT",
    "_RESTACK_TICKS",
    "_STRANDS",
    "_VOID",
    "_WEATHER",
    "FilamentChatWindow",
    "FilamentField",
    "FilamentFloatBar",
    "Weather",
    "_alog",
    "_ease",
    "_fade",
    "_home_desk_index",
    "_lit",
    "_mix",
    "_orb_key",
    "_orb_stamp",
    "_paint_orb_direct",
    "_paint_soft_orb",
    "_tone",
    "_union_desks",
    "attach_on_rect",
    "choose_span_desks",
    "chrome_band_on_glass",
    "clamp_filament_span",
    "clear_orb_stamps",
    "filament_chosen_desks",
    "filament_row_desks",
    "filament_row_geometry",
    "filament_span_geometry",
    "filament_work_region",
    "home_band_from_union",
    "home_band_in_window",
    "warm_orb_stamps",
]


class FilamentField:
    """Sim + painter for the filament stream. Lives on ArelisWindow."""

    def __init__(self) -> None:
        rng = random.Random(11)
        self.state: Weather = "idle"
        self.span = 1
        self._desk_left = 0.0
        self._desk_w = 0.0
        self.form = 0.0
        self.speed = 0.08
        self.pulse = 0.0
        self.warm = 0.0
        self.words = 0.0
        self.time = 0.0
        self._open: set[str] = set()
        self._hidden: set[str] = set()
        self._live: set[str] = set()
        self._hot: set[str] = set()
        self._live_phase = 0.0
        self._tethers: dict[str, dict] = {}
        self.hub: QPointF | None = None
        # Her chest bone on screen (quick surface, every frame she is posed): the chat strand
        # starts here, so it leaves her body where a reach would, and follows her animation.
        self.heart: QPointF | None = None
        # The quick surface's orbit tree stands for the ring (OrbitState sets this): the tiles
        # then sit on fixed points of its crown (crown_point), not riding the current.
        self.crown = False
        # Window x where her band starts (Filament): the ring, ask and reality stay left of it.
        self.band_left: float | None = None
        # Load sequence: 1.0 is a full ring. begin_ring_growth drops it to 0,
        # waits for her, then eases it back so the ring grows out of the hub.
        self.ring_grow = 1.0
        self._ring_phase = ""
        # True once begin_ring_growth has run: before it the ring (and the GPU tree) is not up yet.
        self.ring_started = False
        self._ring_wait = 0.0
        self._ring_gate: Callable[[], bool] | None = None
        # Seconds the titles have been fading in (TITLE_FADE_S is fully shown).
        self._title_age = TITLE_FADE_S
        # True while a title or bead point is worked out: they hang on the settled ring.
        self._pin = False
        self._load = ""
        # True when QuickOrbit.qml draws dust on the GPU, so Python skips ticking/copying it.
        self.gpu_dust = False
        self.dust = []
        for i in range(_DUST):
            size = 0.5 + rng.random() ** 2.2 * 3.6
            spread = 0.28 if size > 2.4 else 0.46
            self.dust.append(
                {
                    "t": 0.5 + (rng.random() * 2 - 1) * spread,
                    "s": (rng.random() * 2 - 1) * 1.15,
                    "z": rng.random() ** 1.7,
                    "size": size,
                    "life": rng.random(),
                    "strand": float(i % _STRANDS),
                    "hot": rng.random() < 0.14,
                }
            )

    def set_state(self, state: Weather) -> None:
        if state in _WEATHER:
            self.state = state

    def set_span(
        self,
        screens: int,
        desk_left: float = 0.0,
        desk_width: float = 0.0,
    ) -> None:
        self.span = max(1, min(3, int(screens)))
        self._desk_left = max(0.0, float(desk_left))
        self._desk_w = max(0.0, float(desk_width))

    def set_load(self, name: str) -> None:
        """Extra paint cost on the desk, currently just `camera`."""
        self._load = str(name or "")

    def atmosphere_ms(self) -> int:
        """Field timer: 33 ms (30 Hz), 40 ms on a 3-span desk, 50 ms with the camera live.

        Fixed, not stretched by paint cost. The old pacing (max(33, 3x smoothed paint
        ms)) dated from when the field painted on the UI thread. With the paint on the
        worker it only capped the orbit, and the slow cold first paint stretched the
        interval for seconds after startup. The worker now drops ticks while a frame is
        in flight (FieldRenderer.request), which bounds the cost instead. Not 16 ms:
        that flat rate cost her frames in the Windows bench.
        """
        if self._load == "camera":
            return 50
        if self.span >= 3:
            return 40
        return 33

    def strand_steps(self, w: float) -> int:
        """Segments per strand. Caps so a 7680 desk stays drawable."""
        return 96 + min(48, max(0, int(float(w) / 90)))

    def dust_draw_stride(self, w: float) -> int:
        """Draw every Nth grain. Sim still walks all 1100."""
        stride = 1
        if w >= 7000:
            stride = 3
        elif w >= 4000:
            stride = 2
        if self._load == "camera":
            stride += 1
        return min(4, stride)

    def dirty_rect(self, rect: QRect) -> QRect:
        """Horizontal band the current actually occupies. Not the whole HWND.

        Idle is a tall ellipse; the unwrapped wave is a short ribbon. Using
        only the wave left the apex uncleared, dashed ghosts above `days`.
        """
        w, h = rect.width(), rect.height()
        if w <= 0 or h <= 0:
            return QRect(rect)
        _cx, cy, _rx, ry = self.ellipse(rect)
        amp = h * 0.11 * 1.28 + 40.0
        # Titles sit a pad outside the bead; dust sways past the rim.
        reach = max(amp, ry) + 96.0
        top = int(cy - reach)
        bot = int(cy + reach)
        prompt = self.prompt_rect(rect)
        if prompt.isValid():
            top = min(top, prompt.top() - 8)
            bot = max(bot, prompt.bottom() + 8)
        for tether in self._tethers.values():
            if float(tether.get("grow", 0)) < 0.02:
                continue
            end = tether["end"]
            top = min(top, int(end.y()) - 20)
            bot = max(bot, int(end.y()) + 20)
        for name in FREE_FLOATS:
            if name in self._hidden:
                continue
            p = self.bead_point(name, rect)
            reach = int(_REALITY_RY * _REALITY_RINGS[-1]) + 20
            top = min(top, int(p.y()) - reach - int(_REALITY_TITLE_LIFT))
            bot = max(bot, int(p.y()) + reach)
        top = max(rect.top(), top)
        bot = min(rect.bottom() + 1, bot)
        if bot <= top:
            return QRect(rect)
        return QRect(rect.left(), top, w, bot - top)

    def overlay_rect(self, rect: QRect) -> QRect:
        """The box paint_unported draws in: every bead with its halo, the reality orbit with its
        title, the stems and the tethers' curves. The worker paints only this box, so the
        surface clears and uploads a fraction of the window each tick, not all of it."""
        pts: list[QPointF] = []
        for name, _t, _pad in FLOATS:
            if name in self._hidden:
                continue
            pts.append(self.bead_point(name, rect))
            if name not in FREE_FLOATS and name not in self._open and name not in self._tethers:
                pts.append(self.anchor_point(name, rect))
                pts.append(self.title_point(name, rect))
        for name, tether in self._tethers.items():
            if float(tether["grow"]) < 0.02:
                continue
            start, end = self.thread_start(name, rect), tether["end"]
            pts.extend(self._tether_point(start, end, i / 8) for i in range(9))
        if not pts:
            return QRect()
        # The widest stamp: the reality bead's halo with its rings and title lift.
        margin = max(48.0, _REALITY_RX * _REALITY_RINGS[-1] + 12.0, _REALITY_TITLE_LIFT + 20.0)
        left = min(p.x() for p in pts) - margin
        top = min(p.y() for p in pts) - margin
        right = max(p.x() for p in pts) + margin
        bot = max(p.y() for p in pts) + margin
        box = QRect(math.floor(left), math.floor(top), 0, 0)
        box.setRight(math.ceil(right))
        box.setBottom(math.ceil(bot))
        return box.intersected(rect)

    def begin_ring_growth(self, she_is_up: Callable[[], bool] | None = None) -> None:
        """Start the Filament load: she shows first, then the ring grows from her hub."""
        self.ring_grow = 0.0
        self._ring_phase = "wait"
        self.ring_started = True
        self._ring_wait = 0.0
        self._ring_gate = she_is_up
        self._title_age = 0.0
        _alog("filament load", step="she appears")

    def tree_built(self) -> bool:
        """The load has run: she is up and the ring has grown and settled."""
        return self.ring_started and self._ring_phase == ""

    def _tick_ring(self, dt: float) -> None:
        if self._ring_phase == "":
            self._title_age = min(TITLE_FADE_S, self._title_age + dt)
        if self._ring_phase == "wait":
            self._ring_wait += dt
            gate = self._ring_gate
            ready = gate is None or bool(gate())
            if ready or self._ring_wait >= RING_WAIT_MAX_S:
                self._ring_phase = "grow"
                hub = self.hub
                where = f"{int(hub.x())},{int(hub.y())}" if hub is not None else "centre"
                _alog("filament load", step="ring grows", origin=where)
            return
        if self._ring_phase == "grow":
            self.ring_grow = min(1.0, self.ring_grow + dt / RING_GROW_S)
            if self.ring_grow >= 1.0:
                self._ring_phase = ""
                _alog("filament load", step="ring settled")

    def title_show(self) -> float:
        """0..1 opacity of the tile titles and beads: an InOutSine fade once the ring settles."""
        t = max(0.0, min(1.0, self._title_age / TITLE_FADE_S))
        return 0.5 - 0.5 * math.cos(math.pi * t)

    def ring_scale(self) -> float:
        """Eased 0..1 size of the ring during the load (smoothstep, calm both ends)."""
        g = max(0.0, min(1.0, self.ring_grow))
        return g * g * (3.0 - 2.0 * g)

    def tick(self, dt: float) -> None:
        dt = min(0.05, max(0.0, float(dt)))
        self._tick_ring(dt)
        want = _WEATHER[self.state]
        self.form = _ease(self.form, want["form"], dt, 1.85)
        self.speed = _ease(self.speed, want["speed"], dt, 1.1)
        self.pulse = _ease(self.pulse, want["pulse"], dt, 0.9)
        self.warm = _ease(self.warm, want["warm"], dt, 1.2)
        self.words = _ease(self.words, want["words"], dt, 0.8)
        self.time += dt * self.speed * 1.7
        if self._live:
            self._live_phase += dt * 3.7
        for name, tether in list(self._tethers.items()):
            reach = 0.32 if tether["want"] > 0.5 else 0.48
            tether["grow"] = _ease(tether["grow"], tether["want"], dt, reach)
            if tether["want"] <= 0.0 and tether["grow"] < 0.02:
                del self._tethers[name]
        if not self.gpu_dust:
            for d in self.dust:
                d["t"] += dt * (0.012 + self.speed * 0.028) * (0.5 + d["z"])
                if d["t"] > 0.96 or d["t"] < 0.04:
                    d["t"] = 0.08 + random.random() * 0.84
                    d["life"] = 0.0
                d["life"] += dt * 0.16

    def ellipse(self, rect: QRect, settled: bool = False) -> tuple[float, float, float, float]:
        """The ring; settled skips the load growth (where it comes to rest)."""
        w, h = float(rect.width()), float(rect.height())
        desk = self._desk_width(w)
        if self.band_left is not None:
            home = self.home_rect(rect)
            desk = float(home.width())
            cx = home.left() + desk * 0.5
        elif self._desk_w > 80.0:
            cx = rect.left() + self._desk_left + desk * 0.5
        else:
            cx = rect.left() + w * 0.5
        cy = rect.top() + h * 0.40
        rx = min(desk * 0.48, h * 0.44)
        ry = rx * 0.50
        g = 1.0 if settled or self._pin else self.ring_scale()
        if g < 1.0:
            # Grows out of her hub: the centre slides from the hub, the radii open.
            if self.hub is not None:
                cx = self.hub.x() + (cx - self.hub.x()) * g
                cy = self.hub.y() + (cy - self.hub.y()) * g
            rx *= max(g, 0.01)
            ry *= max(g, 0.01)
        return cx, cy, rx, ry

    def set_open_faces(self, names: set[str]) -> None:
        self._open = set(names)

    def set_hidden_faces(self, names: set[str]) -> None:
        self._hidden = set(names)

    def set_live_faces(self, names: set[str]) -> None:
        """Titles that should breathe, a turn, a yes, an unread."""
        self._live = set(names)

    def set_hot(self, names: set[str]) -> None:
        """Bead under a hand aperture. Glow only, not a click."""
        self._hot = set(names)

    def is_live(self, name: str) -> bool:
        return name in self._live

    def live_breath(self) -> float:
        """0..1, ~1.7s period. Independent of unwrap speed so it stays a clock."""
        return 0.5 + 0.5 * math.sin(self._live_phase)

    def bind_tether(self, name: str, end: QPointF | None) -> None:
        """Grow a faint strand from the current to an open plate. None lets it die."""
        if end is None:
            if name in self._tethers:
                self._tethers[name]["want"] = 0.0
            return
        cur = self._tethers.get(name)
        if cur is None:
            self._tethers[name] = {"end": QPointF(end), "grow": 0.0, "want": 1.0}
            return
        cur["end"] = QPointF(end)
        cur["want"] = 1.0

    def set_hub(self, point: QPointF | None, band_left: float | None = None) -> None:
        """Her centre in the band. Threads start here and the ring grows out of it, to settle
        on the desk left of band_left (where her band starts); None in other rooms."""
        self.hub = QPointF(point) if point is not None else None
        self.band_left = float(band_left) if point is not None and band_left is not None else None

    def set_heart(self, point: QPointF | None) -> None:
        self.heart = QPointF(point) if point is not None else None

    def thread_start(self, name: str, rect: QRect) -> QPointF:
        """Where an open tile's strand starts: her chest (tracked), else her hub."""
        if self.heart is not None and self.hub is not None:
            return QPointF(self.heart)
        if self.hub is not None:
            return QPointF(self.hub)
        return self.bead_point(name, rect)

    def spawn_origin(self, name: str, plate: QRect, rect: QRect) -> QPointF:
        """The one point a tile grows from and its strand meets: the end of its filament.

        `plate` is the tile in window coordinates. Tethers bind here and the
        opening seed is centred here, so the plate grows out of its own thread.
        """
        return attach_on_rect(plate, self.thread_start(name, rect))

    def hub_threads(self, rect: QRect) -> list[tuple[QPointF, QPointF]]:
        """Strands from her hub to the near side of the ring (start, end)."""
        if self.hub is None:
            return []
        cx, cy, rx, ry = self.ellipse(rect)
        base = math.atan2((self.hub.y() - cy) / max(ry, 1.0), (self.hub.x() - cx) / max(rx, 1.0))
        out = []
        for k in (-1, 0, 1):
            ang = base + k * 0.32
            end = QPointF(cx + math.cos(ang) * rx, cy + math.sin(ang) * ry)
            out.append((QPointF(self.hub), end))
        return out

    def tether_grow(self, name: str) -> float:
        cur = self._tethers.get(name)
        return float(cur["grow"]) if cur is not None else 0.0

    def spec(self, name: str) -> tuple[float, float] | None:
        for key, t, pad in FLOATS:
            if key == name:
                return t, float(pad)
        return None

    def anchor_point(self, name: str, rect: QRect) -> QPointF:
        """Point on the light itself. Titles sit a pad outside this."""
        if name in FREE_FLOATS:
            return self._free_bead(rect)
        found = self.spec(name)
        if found is None:
            cx, cy, _rx, _ry = self.ellipse(rect)
            return QPointF(cx, cy)
        if self.crown:
            return self.crown_point(name, rect)
        return self._point(found[0], 2.0, rect)

    def _resting_crown_point(self, name: str, rect: QRect) -> QPointF:
        """Static crown node coordinate without slow breathing drift, keeping label text steady."""
        j = next(i for i, (key, _t, _p) in enumerate(FLOATS) if key == name)
        cx, cy, rx, ry = self.ellipse(rect)
        ang = math.radians(CROWN_DEG[j])
        rad = 0.9
        return QPointF(cx + math.cos(ang) * rx * rad, cy + math.sin(ang) * ry * rad)

    def crown_point(self, name: str, rect: QRect) -> QPointF:
        """A tile's light on the tree's crown: a fixed point of the ring, drifting a few px.

        The tips used to ride the current (round the ring, and out to the full-width ribbon
        when she thinks), so the limbs swept the whole window. Here they stay in the crown.
        """
        j = next(i for i, (key, _t, _p) in enumerate(FLOATS) if key == name)
        cx, cy, rx, ry = self.ellipse(rect)
        ang = math.radians(CROWN_DEG[j]) + 0.035 * math.sin(self.time * 0.6 + j * 1.9)
        rad = 0.9 * (1.0 + 0.02 * math.sin(self.time * 0.45 + j * 2.3))
        return QPointF(cx + math.cos(ang) * rx * rad, cy + math.sin(ang) * ry * rad)

    def reality_center(self, rect: QRect) -> QPointF:
        """Reality's resting point, before its few px of drift."""
        home = self.home_rect(rect)
        if not home.isValid():
            home = QRect(rect)
        return QPointF(home.left() + _REALITY_INSET_X, home.top() + _REALITY_INSET_Y)

    def _free_bead(self, rect: QRect) -> QPointF:
        """Reality sits off the current, alone in the home desk's top-left corner."""
        c = self.reality_center(rect)
        x, y = c.x(), c.y()
        sway = math.sin(self.time * 0.70 + 1.3) * 3.0
        bob = math.cos(self.time * 0.55) * 2.5
        return QPointF(x + sway, y + bob)

    def _radial(self, name: str, rect: QRect, pad: float) -> QPointF:
        p = self.anchor_point(name, rect)
        cx, cy, _rx, _ry = self.ellipse(rect)
        dx, dy = p.x() - cx, p.y() - cy
        length = math.hypot(dx, dy) or 1.0
        return QPointF(p.x() + dx / length * pad, p.y() + dy / length * pad)

    def bead_point(self, name: str, rect: QRect) -> QPointF:
        """The tile's own particle, off the dust, same motion as the word."""
        if name in FREE_FLOATS:
            return self._free_bead(rect)
        found = self.spec(name)
        pad = float(found[1]) if found is not None else 58.0
        return self._radial(name, rect, pad * 0.62)

    def hit_float(self, pos: QPoint, rect: QRect) -> str | None:
        """Which tile bead or name-chip is under the point."""
        best: str | None = None
        best_d = 1e9
        for name, _t, _pad in FLOATS:
            if name in self._hidden:
                continue
            a = self.bead_point(name, rect)
            # The glow is wider than the old 26px dot. A pinch lands on it.
            reach = _REALITY_HIT if name in FREE_FLOATS else 44.0
            dist = math.hypot(pos.x() - a.x(), pos.y() - a.y())
            if dist < reach and dist < best_d:
                best = name
                best_d = dist
            if name in self._open:
                continue
            title = self.title_point(name, rect)
            title_reach = 56.0 if name in FREE_FLOATS else 52.0
            tdist = math.hypot(pos.x() - title.x(), pos.y() - title.y())
            if tdist < title_reach and tdist < best_d:
                best = name
                best_d = tdist
        return best

    def float_points(self, name: str, rect: QRect) -> tuple[QPointF, QPointF]:
        """On the settled ring: a title never rides the ring out of her hub."""
        pin, self._pin = self._pin, True
        try:
            return self._float_points(name, rect)
        finally:
            self._pin = pin

    def _float_points(self, name: str, rect: QRect) -> tuple[QPointF, QPointF]:
        """(bead_point, title_point) for one float, with the anchor and ring worked out once."""
        if name in FREE_FLOATS:
            c = self.reality_center(rect)
            return self._free_bead(rect), QPointF(c.x(), c.y() - _REALITY_TITLE_LIFT)
        found = self.spec(name)
        cx, cy, _rx, _ry = self.ellipse(rect)
        if found is None:
            return QPointF(cx, cy), QPointF(cx, cy)
        p = self.crown_point(name, rect) if self.crown else self._point(found[0], 2.0, rect)
        dx, dy = p.x() - cx, p.y() - cy
        length = math.hypot(dx, dy) or 1.0
        ux, uy = dx / length, dy / length
        bead_pad, title_pad = float(found[1]) * 0.62, float(found[1]) + 18.0
        tp = self._resting_crown_point(name, rect) if self.crown else p
        tdx, tdy = tp.x() - cx, tp.y() - cy
        tlen = math.hypot(tdx, tdy) or 1.0
        tux, tuy = tdx / tlen, tdy / tlen
        return (
            QPointF(p.x() + ux * bead_pad, p.y() + uy * bead_pad),
            QPointF(tp.x() + tux * title_pad, tp.y() + tuy * title_pad),
        )

    def title_point(self, name: str, rect: QRect) -> QPointF:
        if name in FREE_FLOATS:
            c = self.reality_center(rect)
            return QPointF(c.x(), c.y() - _REALITY_TITLE_LIFT)
        found = self.spec(name)
        if found is None:
            cx, cy, _rx, _ry = self.ellipse(rect)
            return QPointF(cx, cy)
        if self.crown:
            return self._float_points(name, rect)[1]
        return self._radial(name, rect, float(found[1]) + 18.0)

    def home_rect(self, rect: QRect) -> QRect:
        """The primary desk, short of her band. Ask + chrome stay inside this, even on a 3-span."""
        w, h = float(rect.width()), float(rect.height())
        desk = self._desk_width(w)
        if self._desk_w > 80.0:
            home = QRect(int(rect.left() + self._desk_left), rect.top(), int(desk), int(h))
        else:
            home = QRect(rect)
        if self.band_left is not None and home.left() < self.band_left <= home.right():
            home.setRight(int(self.band_left) - 1)
        return home

    def prompt_point(self, rect: QRect) -> QPointF:
        """The ask cluster ('say "hey arelis"' and the talk icon): top centre of its box, in
        the window's top right corner under the title bar, clear of the tree and her figure."""
        return QPointF(rect.right() - PROMPT_INSET_X, rect.top() + PROMPT_INSET_Y)

    def prompt_rect(self, rect: QRect) -> QRect:
        p = self.prompt_point(rect)
        return QRect(int(p.x()) - 200, int(p.y()) - 8, 400, 96)

    def hit_band(self, rect: QRect) -> QRect:
        cx, cy, rx, ry = self.ellipse(rect)
        pad = 48
        return QRect(
            int(cx - rx - pad),
            int(cy - ry - pad),
            int((rx + pad) * 2),
            int((ry + pad) * 2),
        )

    def shape_region(self, rect: QRect, extras: list[QRect] | None = None) -> QRegion:
        """The field is the window. No hole, particles need the void."""
        return QRegion(rect)

    def paint(self, painter: QPainter, rect: QRect) -> None:
        self._paint(painter, rect)

    def _paint(self, painter: QPainter, rect: QRect) -> None:
        paint_field(self, painter, rect)

    def paint_unported(self, painter: QPainter, rect: QRect) -> None:
        paint_unported_field(self, painter, rect)

    def _paint_beads(self, painter: QPainter, rect: QRect) -> None:
        paint_beads(self, painter, rect)

    def _paint_reality_orbit(
        self, painter: QPainter, center: QPointF, show: float = 1.0
    ) -> None:
        paint_reality_orbit(self, painter, center, show)

    def _paint_hub_threads(self, painter: QPainter, rect: QRect) -> None:
        paint_hub_threads(self, painter, rect)

    def _paint_stems(self, painter: QPainter, rect: QRect) -> None:
        paint_stems(self, painter, rect)

    def _paint_stem_lines(self, painter: QPainter, rect: QRect, show: float) -> None:
        paint_stem_lines(self, painter, rect, show)

    def _paint_tethers(self, painter: QPainter, rect: QRect) -> None:
        paint_tethers(self, painter, rect)

    def _tether_point(self, start: QPointF, end: QPointF, u: float) -> QPointF:
        return tether_point(start, end, u)

    def _desk_width(self, w: float) -> float:
        """Home monitor width. The ribbon uses the full window; the coil stays here."""
        if self._desk_w > 80.0:
            return min(self._desk_w, w)
        if self.span >= 2 and w >= 3000:
            return w / float(self.span)
        return w

    def _fade_margin(self, w: float) -> float:
        return max(40.0, self._desk_width(w) * 0.03)

    def _ribbon_half(self, w: float) -> float:
        return max(80.0, w * 0.5 - self._fade_margin(w))

    def _coil(self, t: float, strand: float, rect: QRect) -> QPointF:
        cx, cy, rx, ry = self.ellipse(rect)
        ang = t * math.tau + self.time * 1.05 + strand * 0.35
        rad = 0.90 + 0.10 * math.sin(t * math.tau * 2.0 + strand)
        return QPointF(
            cx + math.cos(ang) * rx * rad,
            cy + math.sin(ang) * ry * rad,
        )

    def _wave(self, t: float, strand: float, rect: QRect, half: float) -> QPointF:
        w, h = rect.width(), rect.height()
        cx = rect.left() + w * 0.5
        cy = rect.top() + h * 0.40
        amp = h * 0.11
        wave = (
            math.sin(t * math.pi * 2.05 + self.time * 0.3 + strand * 0.5) * amp
            + math.sin(t * math.pi * 4.6 + self.time * 0.12) * amp * 0.28
            + (strand - 1.5) * h * 0.01
        )
        return QPointF(cx + (t - 0.5) * 2 * half, cy + wave)

    def _point(self, t: float, strand: float, rect: QRect) -> QPointF:
        x, y = self._point_fn(rect)(t, strand)
        return QPointF(x, y)

    def _point_fn(self, rect: QRect) -> Callable[[float, float], tuple[float, float]]:
        """The current's point at (t, strand), with the per-paint constants taken once.

        Same arithmetic as _coil and _wave in the same order, so the same pixels.
        A field paint asks for about 1600 points; working the ellipse and the
        ribbon halves out for each one was half of a 17 ms paint at 2560 px.
        """
        w, h = rect.width(), rect.height()
        knot = self._desk_width(w)
        full_half = self._ribbon_half(w)
        listen_half = min(max(knot * 0.82, full_half * 0.55), full_half)
        cx, cy, rx, ry = self.ellipse(rect)
        now = self.time
        wcx = rect.left() + w * 0.5
        wcy = rect.top() + h * 0.40
        amp = h * 0.11
        form = self.form
        tau = math.tau
        sin, cos = math.sin, math.cos

        def wave(t: float, strand: float, half: float) -> tuple[float, float]:
            wv = (
                sin(t * math.pi * 2.05 + now * 0.3 + strand * 0.5) * amp
                + sin(t * math.pi * 4.6 + now * 0.12) * amp * 0.28
                + (strand - 1.5) * h * 0.01
            )
            return wcx + (t - 0.5) * 2 * half, wcy + wv

        def point(t: float, strand: float) -> tuple[float, float]:
            ang = t * tau + now * 1.05 + strand * 0.35
            rad = 0.90 + 0.10 * sin(t * tau * 2.0 + strand)
            kx, ky = cx + cos(ang) * rx * rad, cy + sin(ang) * ry * rad
            if form <= 0.5:
                u = form / 0.5
                if u == 0.0:
                    return kx, ky
                lx, ly = wave(t, strand, listen_half)
                return _mix(kx, lx, u), _mix(ky, ly, u)
            u = (form - 0.5) / 0.5
            lx, ly = wave(t, strand, listen_half)
            fx, fy = wave(t, strand, full_half)
            return _mix(lx, fx, u), _mix(ly, fy, u)

        return point

    def _edge_fade(self, x: float, w: float, left: float) -> float:
        local = x - left
        m = self._fade_margin(w)
        if m <= 0.0 or w <= 0.0:
            return 0.0
        if local < m:
            t = max(0.0, local / m)
            return t ** 1.6
        if local > w - m:
            t = max(0.0, (w - local) / m)
            return t ** 1.6
        return 1.0

    @staticmethod
    def _path_fade(t: float) -> float:
        a = 0.08
        if t < a:
            return max(0.0, (t / a) ** 1.5)
        if t > 1.0 - a:
            return max(0.0, ((1.0 - t) / a) ** 1.5)
        return 1.0
