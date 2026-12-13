"""Hand/pointer interaction, two-hand scaling, flicking, and drop helpers for WorldScene."""

from __future__ import annotations

import math
import time
from typing import TYPE_CHECKING

from arelis.spatial.scene_types import (
    HITCH_GAP,
    NEAR_SLACK,
    PEAK_HOLD,
    RADIUS_MAX,
    RADIUS_MIN,
    REGRAB_LOCK,
    SCALE_HOLD,
    SCALE_PAIR_MIN,
    SCALE_RATIO_MAX,
    SCALE_RATIO_MIN,
    SCALE_REACH,
    SCALE_SPAN_MIN,
    STILL_SPEED,
    TRAIL_WINDOW,
    XY_SLEW,
    Disc,
    _wrap,
)

if TYPE_CHECKING:
    from arelis.spatial.scene import WorldScene


def bind_pointer(scene: WorldScene, px: float, py: float, owner: str, pose: str) -> None:
    """Pick the body this pointer is on. A miss is none, not disc 0."""
    scene._hit = None
    if owner:
        for body in scene.bodies:
            if body.holder == owner or body.scaler == owner:
                scene._hit = body
                return
    else:
        for body in scene.bodies:
            if body.attached and not body.holder:
                scene._hit = body
                return
    if pose == "open":
        return
    reach = SCALE_REACH
    best: Disc | None = None
    best_d = 1e9
    for body in scene.bodies:
        dist = scene._sep(body, px, py)
        if dist <= scene._touch_radius(body) + reach and dist < best_d:
            best = body
            best_d = dist
    scene._hit = best


def apply_pointer(
    scene: WorldScene,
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
    now = time.perf_counter() if t is None else float(t)
    px = min(1.0, max(0.0, float(x)))
    py = min(1.0, max(0.0, float(y)))
    scene._pz = None if z is None else min(1.0, max(0.0, float(z)))
    scene._p_ang = None if angle is None else float(angle)
    owner = str(who or "")
    pose = (kind or ("pinch" if grabbing else "open")).lower()
    # A fist is a hard pinch. Callers that still say fist get the pinch.
    if pose == "fist":
        pose = "pinch"
    if pose not in ("open", "pinch"):
        pose = "pinch" if grabbing else "open"
    expire_lost_scaler(scene, now)
    if not scene.bodies:
        return
    bind_pointer(scene, px, py, owner, pose)
    try:
        if pose == "pinch":
            apply_pinch(scene, px, py, owner, now)
        else:
            apply_open(scene, owner, now)
    finally:
        scene._hit = None
        scene._pz = None
        scene._p_ang = None


def mark_grip(scene: WorldScene, owner: str, px: float, py: float, pose: str) -> None:
    if owner:
        scene._grips[owner] = (px, py)
        scene._grip_kind[owner] = pose
        if scene._pz is not None:
            scene._grip_z[owner] = scene._pz


def clear_spin(body: Disc) -> None:
    body._spin_last = None
    body._orbit_last = None
    body._tilt_last = None


def follow_fist(scene: WorldScene, px: float, py: float, now: float) -> None:
    hitch_dt = 0.0
    if scene.disc._pointer_t >= 0:
        hitch_dt = now - scene.disc._pointer_t
    place_held(scene, px, py, hitch_dt=hitch_dt)
    scene.disc.vx = 0.0
    scene.disc.vy = 0.0
    scene._trail.append((now, scene.disc.x, scene.disc.y))
    note_peak(scene, now)
    mark_pointer(scene, now)


def apply_fist_turn(scene: WorldScene) -> None:
    """In-plane aim delta while a grab is held.

    A short bone flips by about half a turn when the hand goes
    edge-on. That spike is not a twist, so it is dropped.
    """
    ang = scene._p_ang
    if ang is None:
        return
    if scene.disc._spin_last is not None:
        delta = _wrap(ang - scene.disc._spin_last)
        if abs(delta) <= 0.5:
            scene.disc.angle += delta
    scene.disc._spin_last = ang


def apply_pinch(scene: WorldScene, px: float, py: float, owner: str, now: float) -> None:
    if scene._hit is None:
        return
    if scene.disc.attached:
        if owner and owner == scene.disc.scaler:
            scene._scaler_lost_at = -1.0
            mark_grip(scene, owner, px, py, "pinch")
            note_scale_hand(scene, owner, now)
            return
        if owner and owner == scene.disc.holder:
            mark_grip(scene, owner, px, py, "pinch")
            if scene.disc.scaler:
                note_scale_hand(scene, owner, now)
            elif scene.disc.size_locked:
                orbit_spin(scene, px, py)
            else:
                follow_fist(scene, px, py, now)
                apply_fist_turn(scene)
            return
        if (
            owner
            and scene.disc.holder
            and owner != scene.disc.holder
            and scene._grip_kind.get(scene.disc.holder) == "pinch"
            and not scene.disc.scaler
            and can_join_scale(scene, px, py)
        ):
            mark_grip(scene, owner, px, py, "pinch")
            scene.disc.scaler = owner
            scene._scaler_lost_at = -1.0
            begin_scale(scene)
            scene._scale_seen = {scene.disc.holder, owner}
            update_scale(scene, now)
            scene._scale_seen.clear()
        return
    if not owner:
        return
    if not pinch_in_reach(scene, px, py):
        return
    if scene.disc.size_locked:
        mark_grip(scene, owner, px, py, "pinch")
        partner = other_pinch(scene, owner, px, py)
        if partner is None:
            orbit_spin(scene, px, py)
            return
        scene.disc.attached = True
        scene.disc.holder = partner
        scene.disc.scaler = owner
        scene.disc.vx = 0.0
        scene.disc.vy = 0.0
        scene._lock_hold()
        scene._scaler_lost_at = -1.0
        begin_scale(scene)
        update_scale(scene, now)
        return
    partner = other_pinch(scene, owner, px, py)
    if partner is None:
        replace_close_pending(scene, owner, px, py)
        if not scene.near(px, py):
            mark_grip(scene, owner, px, py, "pinch")
            return
        if (
            owner
            and owner == scene._last_holder
            and scene._released_at >= 0
            and now - scene._released_at < REGRAB_LOCK
        ):
            return
        mark_grip(scene, owner, px, py, "pinch")
        if not scene.disc.attached:
            scene._trail.clear()
            clear_peak(scene)
            clear_hitch(scene)
            clear_spin(scene.disc)
            scene.disc.holder = owner
            scene._lock_hold()
        scene.disc.attached = True
        follow_fist(scene, px, py, now)
        apply_fist_turn(scene)
        return
    mark_grip(scene, owner, px, py, "pinch")
    scene.disc.attached = True
    scene.disc.holder = partner
    scene.disc.scaler = owner
    scene.disc.vx = 0.0
    scene.disc.vy = 0.0
    scene._lock_hold()
    scene._scaler_lost_at = -1.0
    begin_scale(scene)
    update_scale(scene, now)


def orbit_spin(scene: WorldScene, px: float, py: float) -> None:
    """Size locked: one pinch orbits the rim. Does not grab or grow."""
    dx = px - scene.disc.x
    dy = py - scene.disc.y
    if math.hypot(dx, dy) < 1e-6:
        return
    ang = math.atan2(dy, dx)
    if scene.disc._orbit_last is not None:
        scene.disc.angle += _wrap(ang - scene.disc._orbit_last)
    scene.disc._orbit_last = ang


def pair_span_max(scene: WorldScene) -> float:
    return 2.0 * (scene.disc.radius + SCALE_REACH)


def pinch_in_reach(scene: WorldScene, x: float, y: float) -> bool:
    return scene._sep(scene.disc, x, y) <= scene._touch_radius(scene.disc) + SCALE_REACH


def other_pinch(scene: WorldScene, owner: str, px: float, py: float) -> str | None:
    """A second pinch, far enough to be another hand, still on this disc."""
    for who, pose in scene._grip_kind.items():
        if who == owner or pose != "pinch":
            continue
        grip = scene._grips.get(who)
        if grip is None:
            continue
        if not pinch_in_reach(scene, *grip):
            continue
        span = math.hypot(px - grip[0], py - grip[1])
        if SCALE_PAIR_MIN <= span <= pair_span_max(scene):
            return who
    return None


def replace_close_pending(scene: WorldScene, owner: str, px: float, py: float) -> None:
    """Same body, new label. Do not keep both as a stretch pair."""
    for who, pose in list(scene._grip_kind.items()):
        if who == owner or pose != "pinch":
            continue
        if who in scene.held_names():
            continue
        grip = scene._grips.get(who)
        if grip is None:
            continue
        if math.hypot(px - grip[0], py - grip[1]) < SCALE_PAIR_MIN:
            pop_hands(scene, who)


def forget_pending(scene: WorldScene, owner: str) -> None:
    if not owner or owner in scene.held_names():
        return
    pop_hands(scene, owner)


def forget_absent(scene: WorldScene, live: set[str], t: float) -> None:
    """Grips whose hand is gone this frame are not a secret second pinch."""
    names = set(scene._grips) | scene.held_names()
    for who in names:
        if not who or who in live:
            continue
        if who in scene.held_names():
            drop(scene, t=t, who=who)
        else:
            forget_pending(scene, who)


def pop_hands(scene: WorldScene, *names: str) -> None:
    for name in names:
        if name:
            scene._grips.pop(name, None)
            scene._grip_kind.pop(name, None)
            scene._grip_z.pop(name, None)


def apply_open(scene: WorldScene, owner: str, now: float) -> None:
    if owner:
        held = scene._body_for(owner)
        if held is None:
            pop_hands(scene, owner)
            for body in scene.bodies:
                if not body.attached:
                    body._orbit_last = None
            return
        scene._hit = held
    if scene._hit is None:
        if owner:
            pop_hands(scene, owner)
        return
    clear_spin(scene.disc)
    if owner and not scene.disc.attached:
        pop_hands(scene, owner)
        return
    if not scene.disc.attached:
        return
    if scene.disc.scaler and owner and owner == scene.disc.scaler:
        end_scale(scene)
        pop_hands(scene, owner)
        if scene._grip_kind.get(scene.disc.holder) == "pinch" or not scene.disc.holder:
            holder = scene.disc.holder
            scene.disc.attached = False
            scene.disc.holder = ""
            pop_hands(scene, holder)
        return
    if scene.disc.scaler and owner and owner == scene.disc.holder:
        scaler = scene.disc.scaler
        end_scale(scene)
        scene.disc.attached = False
        scene.disc.holder = ""
        pop_hands(scene, owner, scaler)
        return
    if scene.disc.holder and owner and scene.disc.holder != owner:
        pop_hands(scene, owner)
        return
    if scene.disc.holder or not scene.disc.scaler:
        release_disc(scene, now)
    holder, scaler = scene.disc.holder, scene.disc.scaler
    scene.disc.attached = False
    scene.disc.holder = ""
    end_scale(scene)
    pop_hands(scene, holder, scaler)


def is_flicking(scene: WorldScene, who: str = "") -> bool:
    """A still twist must not throw; a sling must."""
    if who:
        body = scene._body_for(who)
    elif scene.bodies:
        body = scene.disc
    else:
        return False
    if body is None:
        if not scene.bodies:
            return False
        body = scene.disc
    return body._peak_speed >= STILL_SPEED


def can_join_scale(scene: WorldScene, x: float, y: float) -> bool:
    if not pinch_in_reach(scene, x, y):
        return False
    holder = scene._grips.get(scene.disc.holder)
    if holder is None:
        return False
    span = math.hypot(float(x) - holder[0], float(y) - holder[1])
    return SCALE_PAIR_MIN <= span <= pair_span_max(scene)


def place_held(scene: WorldScene, px: float, py: float, *, hitch_dt: float = 0.0) -> None:
    lo = scene.disc.radius
    hi = 1.0 - scene.disc.radius
    tx = min(hi, max(lo, px + scene._hold_dx))
    ty = min(hi, max(lo, py + scene._hold_dy))
    if hitch_dt > HITCH_GAP:
        dist = math.hypot(tx - scene.disc.x, ty - scene.disc.y)
        cap = XY_SLEW * hitch_dt
        if dist > cap > 0:
            s = cap / dist
            tx = scene.disc.x + (tx - scene.disc.x) * s
            ty = scene.disc.y + (ty - scene.disc.y) * s
    scene.disc.x = tx
    scene.disc.y = ty
    if (
        scene.disc.kind == "sphere"
        and scene._pz is not None
        and not scene.disc.size_locked
    ):
        # z is depth, not a plane radius. [r, 1-r] parked the ball mid-box.
        scene.disc.z = min(1.0, max(0.0, scene._pz + scene._hold_dz))


def mark_pointer(scene: WorldScene, now: float) -> None:
    """Last pointer + trail velocity. step() coasts that across a pose hitch."""
    scene.disc._pointer_t = now
    scene.disc._pointer_wall = time.perf_counter()
    vx, vy = trail_velocity(scene, now)
    scene.disc._hitch_vx = vx
    scene.disc._hitch_vy = vy


def clear_hitch(scene: WorldScene) -> None:
    scene.disc._pointer_t = -1.0
    scene.disc._pointer_wall = -1.0
    scene.disc._hitch_vx = 0.0
    scene.disc._hitch_vy = 0.0


def expire_lost_scaler(scene: WorldScene, now: float) -> None:
    for body in list(scene.bodies):
        scene._hit = body
        if (
            scene.disc.scaler
            and scene._scaler_lost_at >= 0
            and now - scene._scaler_lost_at > SCALE_HOLD
        ):
            holder = scene.disc.holder
            scaler = scene.disc.scaler
            end_scale(scene)
            scene._scaler_lost_at = -1.0
            scene.disc.attached = False
            scene.disc.holder = ""
            pop_hands(scene, holder, scaler)
    scene._hit = None


def drop(scene: WorldScene, t: float | None = None, *, who: str = "") -> None:
    """Detach. A lost scaler just leaves scale; a lost grab throws."""
    now = time.perf_counter() if t is None else float(t)
    if who:
        body = scene._body_for(who)
        if body is None:
            pop_hands(scene, who)
            return
        scene._hit = body
        try:
            drop_hit(scene, now, who=who)
        finally:
            scene._hit = None
        return
    for body in scene.bodies:
        scene._hit = body
        drop_hit(scene, now, who="")
    scene._hit = None


def drop_hit(scene: WorldScene, now: float, *, who: str) -> None:
    if who and scene.disc.scaler and who == scene.disc.scaler:
        if scene._scaler_lost_at < 0:
            scene._scaler_lost_at = now
        return
    if who and scene.disc.scaler and who == scene.disc.holder:
        holder, scaler = scene.disc.holder, scene.disc.scaler
        if scene._grip_kind.get(who) == "pinch":
            scene.disc.attached = False
            scene.disc.holder = ""
            end_scale(scene)
            pop_hands(scene, holder, scaler)
            return
        release_disc(scene, now)
        scene.disc.attached = False
        scene.disc.holder = ""
        end_scale(scene)
        pop_hands(scene, holder, scaler)
        return
    holder, scaler = scene.disc.holder, scene.disc.scaler
    if scene.disc.attached:
        release_disc(scene, now)
    scene.disc.attached = False
    scene.disc.holder = ""
    end_scale(scene)
    pop_hands(scene, holder, scaler)


def release_disc(scene: WorldScene, t: float) -> None:
    vx, vy = trail_velocity(scene, t)
    speed = (vx * vx + vy * vy) ** 0.5
    if (
        scene._peak_speed > speed
        and scene._peak_t > 0
        and t - scene._peak_t <= PEAK_HOLD
    ):
        vx, vy, speed = scene._peak_vx, scene._peak_vy, scene._peak_speed
    if speed < STILL_SPEED:
        vx, vy, speed = 0.0, 0.0, 0.0
    # z is size. A flick is on the plane, like the discs.
    scene.disc.vx = vx
    scene.disc.vy = vy
    scene.disc.last_release_speed = speed
    scene.last_release_speed = speed
    scene.last_energy = scene.energy()
    scene._last_holder = scene.disc.holder
    scene._released_at = t
    scene._trail.clear()
    clear_peak(scene)
    clear_hitch(scene)


def note_peak(scene: WorldScene, t: float) -> None:
    vx, vy = trail_velocity(scene, t)
    speed = (vx * vx + vy * vy) ** 0.5
    if speed >= scene._peak_speed:
        scene._peak_vx = vx
        scene._peak_vy = vy
        scene._peak_speed = speed
        scene._peak_t = t


def clear_peak(scene: WorldScene) -> None:
    scene._peak_vx = 0.0
    scene._peak_vy = 0.0
    scene._peak_speed = 0.0
    scene._peak_t = 0.0


def begin_scale(scene: WorldScene) -> None:
    a = scene._grips.get(scene.disc.holder)
    b = scene._grips.get(scene.disc.scaler)
    if a is None or b is None:
        scene.disc.scaler = ""
        return
    span = math.hypot(a[0] - b[0], a[1] - b[1])
    scene._scale_last = max(SCALE_SPAN_MIN, span)
    scene.disc._spin_last = math.atan2(b[1] - a[1], b[0] - a[0])
    scene.disc._orbit_last = None
    za = scene._grip_z.get(scene.disc.holder)
    zb = scene._grip_z.get(scene.disc.scaler)
    if za is not None and zb is not None:
        scene.disc._tilt_last = math.atan2(zb - za, max(span, SCALE_SPAN_MIN))
    else:
        scene.disc._tilt_last = None
    scene.disc.vx = 0.0
    scene.disc.vy = 0.0


def end_scale(scene: WorldScene) -> None:
    scene.disc.scaler = ""
    scene._scale_last = 0.0
    scene._scale_seen.clear()
    scene._scaler_lost_at = -1.0
    clear_spin(scene.disc)


def note_scale_hand(scene: WorldScene, who: str, t: float) -> None:
    scene._scale_seen.add(who)
    if (
        scene.disc.holder in scene._scale_seen
        and scene.disc.scaler in scene._scale_seen
    ):
        update_scale(scene, t)
        scene._scale_seen.clear()


def update_scale(scene: WorldScene, t: float) -> None:
    a = scene._grips.get(scene.disc.holder)
    b = scene._grips.get(scene.disc.scaler)
    if a is None or b is None:
        return
    span = math.hypot(a[0] - b[0], a[1] - b[1])
    line = math.atan2(b[1] - a[1], b[0] - a[0])
    if scene.disc._spin_last is not None:
        scene.disc.angle += _wrap(line - scene.disc._spin_last)
    scene.disc._spin_last = line
    za = scene._grip_z.get(scene.disc.holder)
    zb = scene._grip_z.get(scene.disc.scaler)
    if za is not None and zb is not None:
        tilt_now = math.atan2(zb - za, max(span, SCALE_SPAN_MIN))
        if scene.disc._tilt_last is not None:
            scene.disc.tilt += _wrap(tilt_now - scene.disc._tilt_last)
        scene.disc._tilt_last = tilt_now
        scene.disc.tilt = min(math.pi / 2.0, max(-math.pi / 2.0, scene.disc.tilt))
    if span >= SCALE_SPAN_MIN and scene._scale_last >= SCALE_SPAN_MIN:
        ratio = span / scene._scale_last
        ratio = min(SCALE_RATIO_MAX, max(SCALE_RATIO_MIN, ratio))
        if not scene.disc.size_locked:
            scene.disc.radius = min(
                RADIUS_MAX, max(RADIUS_MIN, scene.disc.radius * ratio)
            )
        scene._scale_last = span
    elif span >= SCALE_SPAN_MIN:
        scene._scale_last = span
    if not scene.disc.size_locked:
        mid_x = (a[0] + b[0]) * 0.5
        mid_y = (a[1] + b[1]) * 0.5
        lo = scene.disc.radius
        hi = 1.0 - scene.disc.radius
        scene.disc.x = min(hi, max(lo, mid_x))
        scene.disc.y = min(hi, max(lo, mid_y))
    scene.disc.vx = 0.0
    scene.disc.vy = 0.0
    scene.disc.attached = True
    scene._trail.append((t, scene.disc.x, scene.disc.y))
    note_peak(scene, t)


def trail_velocity(scene: WorldScene, t: float) -> tuple[float, float]:
    # Inclusive window + epsilon so a 100 ms flick is not dropped by float.
    pts = [(ts, x, y) for ts, x, y in scene._trail if t - ts <= TRAIL_WINDOW + 1e-6]
    if len(pts) < 2:
        pts = list(scene._trail)
    if len(pts) < 2:
        return (0.0, 0.0)
    t0, x0, y0 = pts[0]
    t1, x1, y1 = pts[-1]
    dur = t1 - t0
    if dur < 1e-4:
        return (0.0, 0.0)
    return ((x1 - x0) / dur, (y1 - y0) / dur)


def near_any(scene: WorldScene, x: float, y: float) -> bool:
    px, py = float(x), float(y)
    for body in scene.bodies:
        dist = math.hypot(px - body.x, py - body.y)
        if dist <= scene._touch_radius(body) + NEAR_SLACK:
            return True
    return False
