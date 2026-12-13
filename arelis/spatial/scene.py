"""One sphere. Free, it falls on the plane. Held, z is size. Disc stays a 2D type."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

from arelis.spatial.depth import world_to_apparent
from arelis.spatial.scene_hands import (
    apply_fist_turn,
    apply_open,
    apply_pinch,
    apply_pointer,
    begin_scale,
    bind_pointer,
    can_join_scale,
    clear_hitch,
    clear_peak,
    clear_spin,
    drop,
    drop_hit,
    end_scale,
    expire_lost_scaler,
    follow_fist,
    forget_absent,
    forget_pending,
    is_flicking,
    mark_grip,
    mark_pointer,
    near_any,
    note_peak,
    note_scale_hand,
    orbit_spin,
    other_pinch,
    pair_span_max,
    pinch_in_reach,
    place_held,
    pop_hands,
    release_disc,
    replace_close_pending,
    trail_velocity,
    update_scale,
)
from arelis.spatial.scene_physics import (
    body_log,
    bounce_disc,
    collide_pairs,
    disc_energy,
    scene_to_log,
    step_scene,
)
from arelis.spatial.scene_types import (
    BODY_CAP,
    GRAVITY,
    HITCH_GAP,
    HITCH_HOLD,
    LAST_BIND,
    MASS,
    MASS_MAX,
    MASS_MIN,
    MASS_STEP,
    NEAR_SLACK,
    PEAK_HOLD,
    RADIUS_MAX,
    RADIUS_MIN,
    REACH_DEFAULT,
    REACH_MAX,
    REACH_MIN,
    REGRAB_LOCK,
    REST_SPEED,
    RESTITUTION,
    RIM_BAND,
    RIM_FRAC,
    SCALE_HOLD,
    SCALE_PAIR_MIN,
    SCALE_RATIO_MAX,
    SCALE_RATIO_MIN,
    SCALE_REACH,
    SCALE_SPAN_MIN,
    SPAWN_KINDS,
    STILL_SPEED,
    TRAIL_WINDOW,
    XY_SLEW,
    Disc,
    _gain_k,
    _remap_axis,
    _starter_bodies,
    _wrap,
    clamp_reach,
    image_to_world,
    polygon_xy,
)

__all__ = [
    "BODY_CAP",
    "GRAVITY",
    "HITCH_GAP",
    "HITCH_HOLD",
    "LAST_BIND",
    "MASS",
    "MASS_MAX",
    "MASS_MIN",
    "MASS_STEP",
    "NEAR_SLACK",
    "PEAK_HOLD",
    "RADIUS_MAX",
    "RADIUS_MIN",
    "REACH_DEFAULT",
    "REACH_MAX",
    "REACH_MIN",
    "REGRAB_LOCK",
    "RESTITUTION",
    "REST_SPEED",
    "RIM_BAND",
    "RIM_FRAC",
    "SCALE_HOLD",
    "SCALE_PAIR_MIN",
    "SCALE_RATIO_MAX",
    "SCALE_RATIO_MIN",
    "SCALE_REACH",
    "SCALE_SPAN_MIN",
    "SPAWN_KINDS",
    "STILL_SPEED",
    "TRAIL_WINDOW",
    "XY_SLEW",
    "Disc",
    "WorldScene",
    "_gain_k",
    "_remap_axis",
    "_starter_bodies",
    "_wrap",
    "clamp_reach",
    "image_to_world",
    "polygon_xy",
]


@dataclass
class WorldScene:
    """Bodies on one plane. One pinch grabs. Two pinches stretch that one."""

    bodies: list[Disc] = field(default_factory=_starter_bodies)
    last_release_speed: float = 0.0
    last_energy: float = 0.0
    last_verb: str = ""
    _hit: Disc | None = field(default=None, repr=False)
    _pz: float | None = field(default=None, repr=False)
    _p_ang: float | None = field(default=None, repr=False)
    _grips: dict[str, tuple[float, float]] = field(default_factory=dict)
    _grip_kind: dict[str, str] = field(default_factory=dict)
    _undo: list[dict] = field(default_factory=list)
    gravity: bool = True
    selected: Disc | None = field(default=None, repr=False)
    _grip_z: dict[str, float] = field(default_factory=dict)

    @property
    def disc(self) -> Disc:
        if self._hit is not None:
            return self._hit
        if self.bodies:
            return self.bodies[0]
        raise RuntimeError("world is empty")

    def _bind(self, px: float, py: float, owner: str, pose: str) -> None:
        """Pick the body this pointer is on. A miss is none, not disc 0."""
        bind_pointer(self, px, py, owner, pose)

    def spawn(self, kind: str) -> Disc | None:
        """Drop a body near center. None if the box is full or the kind is unknown."""
        name = str(kind or "").strip().lower()
        sides = next((count for label, count in SPAWN_KINDS if label == name), None)
        if sides is None:
            return None
        if len(self.bodies) >= BODY_CAP:
            return None
        radius = 0.10 if sides else 0.12
        x, y = 0.50, 0.36
        for step in range(12):
            gx = 0.50 + 0.07 * ((step % 4) - 1.5)
            gy = 0.36 + 0.07 * (step // 4)
            if all(
                math.hypot(gx - body.x, gy - body.y)
                >= radius + self._touch_radius(body) + 0.01
                for body in self.bodies
            ):
                x, y = gx, gy
                break
        body = Disc(
            x=x,
            y=y,
            z=0.42,
            radius=radius,
            kind=name if sides else "sphere",
            sides=sides,
        )
        self.bodies.append(body)
        return body

    def set_gravity(self, on: bool) -> None:
        """Room g. Off hangs unheld bodies so you can place. Not per-body freeze."""
        self.gravity = bool(on)
        if self.gravity:
            return
        for body in self.bodies:
            if body.attached or body.frozen:
                continue
            body.vy = 0.0

    def body_at(self, x: float, y: float) -> Disc | None:
        """Topmost body under the pointer. Last spawned wins a tie."""
        px, py = float(x), float(y)
        hit: Disc | None = None
        for body in self.bodies:
            if self._sep(body, px, py) <= self._touch_radius(body) + NEAR_SLACK:
                hit = body
        return hit

    def select_at(self, x: float, y: float) -> Disc | None:
        self.selected = self.body_at(x, y)
        return self.selected

    def delete(self, body: Disc | None = None) -> bool:
        """Remove a body. An empty box is valid — do not respawn."""
        target = body if body is not None else self.selected
        if target is None or target not in self.bodies:
            return False
        if target.attached:
            who = target.holder or target.scaler
            self.drop(who=who)
        self.bodies.remove(target)
        if self.selected is target:
            self.selected = None
        return True

    def _sep(self, body: Disc, px: float, py: float) -> float:
        """Pick in the plane. z is for place, not hit — a desk z is never 0.42."""
        return math.hypot(px - body.x, py - body.y)

    def _touch_radius(self, body: Disc) -> float:
        """The silhouette you can hit. Never smaller than the solid body."""
        if body.kind == "sphere":
            return max(body.radius, world_to_apparent(body.radius, body.z))
        return body.radius

    def _lock_hold(self) -> None:
        """Snap xy to the pointer. Keep z so a far estimator does not leap."""
        self._hold_dx = 0.0
        self._hold_dy = 0.0
        if self.disc.kind == "sphere" and self._pz is not None:
            self._hold_dz = self.disc.z - self._pz
        else:
            self._hold_dz = 0.0

    def _body_for(self, owner: str) -> Disc | None:
        if not owner:
            return None
        for body in self.bodies:
            if body.holder == owner or body.scaler == owner:
                return body
        return None

    def held_names(self) -> set[str]:
        names: set[str] = set()
        for body in self.bodies:
            if body.holder:
                names.add(body.holder)
            if body.scaler:
                names.add(body.scaler)
        return names

    def target(self, t: float | None = None) -> Disc | None:
        """The referent of “this”. One held body, or the last drop within τ.

        Two held at once is unbound — do not guess.
        """
        held = [body for body in self.bodies if body.attached]
        if len(held) == 1:
            return held[0]
        if len(held) > 1:
            return None
        now = time.perf_counter() if t is None else float(t)
        best: Disc | None = None
        best_at = -1.0
        for body in self.bodies:
            if body._released_at >= 0 and now - body._released_at <= LAST_BIND:
                if body._released_at >= best_at:
                    best = body
                    best_at = body._released_at
        return best

    def apply_verb(self, verb: str, t: float | None = None) -> dict | None:
        """Mutate the bound body this frame. None if nothing is selected."""
        name = str(verb or "").strip().lower()
        if name == "undo":
            return self._pop_undo()
        body = self.target(t)
        if body is None:
            self.last_verb = ""
            return None
        self._push_undo(body)
        if name == "heavier":
            body.mass = min(MASS_MAX, body.mass * MASS_STEP)
        elif name == "lighter":
            body.mass = max(MASS_MIN, body.mass / MASS_STEP)
        elif name == "freeze":
            body.frozen = True
            if not body.attached:
                body.vx = 0.0
                body.vy = 0.0
        elif name == "unfreeze":
            body.frozen = False
        else:
            self._undo.pop()
            self.last_verb = ""
            return None
        self.last_verb = name
        return {
            "verb": name,
            "mass": body.mass,
            "frozen": body.frozen,
        }

    def _body_index(self, body: Disc) -> int:
        for i, item in enumerate(self.bodies):
            if item is body:
                return i
        return 0

    def _push_undo(self, body: Disc) -> None:
        self._undo.append(
            {
                "i": self._body_index(body),
                "mass": body.mass,
                "frozen": body.frozen,
                "vx": body.vx,
                "vy": body.vy,
                "x": body.x,
                "y": body.y,
                "z": body.z,
            }
        )
        if len(self._undo) > 24:
            self._undo.pop(0)

    def _pop_undo(self) -> dict | None:
        if not self._undo:
            self.last_verb = ""
            return None
        snap = self._undo.pop()
        i = int(snap.get("i") or 0)
        if i < 0 or i >= len(self.bodies):
            self.last_verb = ""
            return None
        body = self.bodies[i]
        body.mass = float(snap["mass"])
        body.frozen = bool(snap["frozen"])
        body.vx = float(snap["vx"])
        body.vy = float(snap["vy"])
        body.x = float(snap["x"])
        body.y = float(snap["y"])
        body.z = float(snap.get("z", body.z))
        self.last_verb = "undo"
        return {"verb": "undo", "mass": body.mass, "frozen": body.frozen}

    @property
    def _trail(self):
        return self.disc._trail

    @property
    def _peak_vx(self) -> float:
        return self.disc._peak_vx

    @_peak_vx.setter
    def _peak_vx(self, value: float) -> None:
        self.disc._peak_vx = value

    @property
    def _peak_vy(self) -> float:
        return self.disc._peak_vy

    @_peak_vy.setter
    def _peak_vy(self, value: float) -> None:
        self.disc._peak_vy = value

    @property
    def _peak_speed(self) -> float:
        return self.disc._peak_speed

    @_peak_speed.setter
    def _peak_speed(self, value: float) -> None:
        self.disc._peak_speed = value

    @property
    def _peak_t(self) -> float:
        return self.disc._peak_t

    @_peak_t.setter
    def _peak_t(self, value: float) -> None:
        self.disc._peak_t = value

    @property
    def _released_at(self) -> float:
        return self.disc._released_at

    @_released_at.setter
    def _released_at(self, value: float) -> None:
        self.disc._released_at = value

    @property
    def _last_holder(self) -> str:
        return self.disc._last_holder

    @_last_holder.setter
    def _last_holder(self, value: str) -> None:
        self.disc._last_holder = value

    @property
    def _scale_last(self) -> float:
        return self.disc._scale_last

    @_scale_last.setter
    def _scale_last(self, value: float) -> None:
        self.disc._scale_last = value

    @property
    def _scale_seen(self) -> set[str]:
        return self.disc._scale_seen

    @_scale_seen.setter
    def _scale_seen(self, value: set[str]) -> None:
        self.disc._scale_seen = value

    @property
    def _hold_dx(self) -> float:
        return self.disc._hold_dx

    @_hold_dx.setter
    def _hold_dx(self, value: float) -> None:
        self.disc._hold_dx = value

    @property
    def _hold_dy(self) -> float:
        return self.disc._hold_dy

    @_hold_dy.setter
    def _hold_dy(self, value: float) -> None:
        self.disc._hold_dy = value

    @property
    def _hold_dz(self) -> float:
        return self.disc._hold_dz

    @_hold_dz.setter
    def _hold_dz(self, value: float) -> None:
        self.disc._hold_dz = value

    @property
    def _scaler_lost_at(self) -> float:
        return self.disc._scaler_lost_at

    @_scaler_lost_at.setter
    def _scaler_lost_at(self, value: float) -> None:
        self.disc._scaler_lost_at = value

    def apply_pointer(
        self,
        x: float,
        y: float,
        grabbing: bool,
        t: float | None = None,
        *,
        who: str = "",
        kind: str | None = None,
        z: float | None = None,
        angle: float | None = None,
    ) -> None:
        apply_pointer(self, x, y, grabbing, t, who=who, kind=kind, z=z, angle=angle)

    def _mark_grip(self, owner: str, px: float, py: float, pose: str) -> None:
        mark_grip(self, owner, px, py, pose)

    def _clear_spin(self, body: Disc) -> None:
        clear_spin(body)

    def _follow_fist(self, px: float, py: float, now: float) -> None:
        follow_fist(self, px, py, now)

    def _apply_fist_turn(self) -> None:
        apply_fist_turn(self)

    def _apply_pinch(self, px: float, py: float, owner: str, now: float) -> None:
        apply_pinch(self, px, py, owner, now)

    def _orbit_spin(self, px: float, py: float) -> None:
        orbit_spin(self, px, py)

    def _pair_span_max(self) -> float:
        return pair_span_max(self)

    def _pinch_in_reach(self, x: float, y: float) -> bool:
        return pinch_in_reach(self, x, y)

    def _other_pinch(self, owner: str, px: float, py: float) -> str | None:
        return other_pinch(self, owner, px, py)

    def _replace_close_pending(self, owner: str, px: float, py: float) -> None:
        replace_close_pending(self, owner, px, py)

    def forget_pending(self, owner: str) -> None:
        forget_pending(self, owner)

    def forget_absent(self, live: set[str], t: float) -> None:
        forget_absent(self, live, t)

    def _pop_hands(self, *names: str) -> None:
        pop_hands(self, *names)

    def _apply_open(self, owner: str, now: float) -> None:
        apply_open(self, owner, now)

    def is_flicking(self, who: str = "") -> bool:
        return is_flicking(self, who)

    def near(self, x: float, y: float) -> bool:
        if not self.bodies:
            return False
        return self._sep(self.disc, x, y) <= self._touch_radius(self.disc) + NEAR_SLACK

    def near_any(self, x: float, y: float) -> bool:
        return near_any(self, x, y)

    def on_rim(self, x: float, y: float) -> bool:
        if not self.bodies:
            return False
        dist = math.hypot(float(x) - self.disc.x, float(y) - self.disc.y)
        band = max(RIM_BAND, self.disc.radius * RIM_FRAC)
        return abs(dist - self.disc.radius) <= band

    def _can_join_scale(self, x: float, y: float) -> bool:
        return can_join_scale(self, x, y)

    def _place_held(self, px: float, py: float, *, hitch_dt: float = 0.0) -> None:
        place_held(self, px, py, hitch_dt=hitch_dt)

    def _mark_pointer(self, now: float) -> None:
        mark_pointer(self, now)

    def _clear_hitch(self) -> None:
        clear_hitch(self)

    def _expire_lost_scaler(self, now: float) -> None:
        expire_lost_scaler(self, now)

    def drop(self, t: float | None = None, *, who: str = "") -> None:
        drop(self, t, who=who)

    def _drop_hit(self, now: float, *, who: str) -> None:
        drop_hit(self, now, who=who)

    def energy(self, body: Disc | None = None) -> float:
        return disc_energy(self, body)

    def _body_log(self, body: Disc) -> dict:
        return body_log(self, body)

    def to_log(self) -> dict:
        return scene_to_log(self)

    def reset(self) -> None:
        self.bodies = _starter_bodies()
        self._hit = None
        self.last_release_speed = 0.0
        self.last_energy = 0.0
        self.last_verb = ""
        self._grips.clear()
        self._grip_kind.clear()
        self._grip_z.clear()
        self._undo.clear()
        self._pz = None
        self.gravity = True
        self.selected = None

    def step(self, dt: float) -> None:
        step_scene(self, dt)

    def _release(self, t: float) -> None:
        release_disc(self, t)

    def _note_peak(self, t: float) -> None:
        note_peak(self, t)

    def _clear_peak(self) -> None:
        clear_peak(self)

    def _begin_scale(self) -> None:
        begin_scale(self)

    def _end_scale(self) -> None:
        end_scale(self)

    def _note_scale_hand(self, who: str, t: float) -> None:
        note_scale_hand(self, who, t)

    def _update_scale(self, t: float) -> None:
        update_scale(self, t)

    def _trail_velocity(self, t: float) -> tuple[float, float]:
        return trail_velocity(self, t)

    def _bounce(self) -> None:
        bounce_disc(self)

    def _collide_pairs(self) -> None:
        collide_pairs(self)
