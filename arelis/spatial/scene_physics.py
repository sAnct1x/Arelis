"""Semi-implicit Euler integration, wall bounce, collisions, energy, and take logging."""

from __future__ import annotations

import math
import time
from typing import TYPE_CHECKING

from arelis.spatial.scene_types import GRAVITY, HITCH_GAP, HITCH_HOLD, REST_SPEED, RESTITUTION, Disc

if TYPE_CHECKING:
    from arelis.spatial.scene import WorldScene


def disc_energy(scene: WorldScene, body: Disc | None = None) -> float:
    """Mechanical E = KE + PE. Floor is y = 1 − radius. Engine, not the 9B."""
    disc = body
    if disc is None:
        if not scene.bodies:
            return 0.0
        disc = scene.disc
    ke = 0.5 * disc.mass * (disc.vx**2 + disc.vy**2)
    height = max(0.0, (1.0 - disc.radius) - disc.y)
    pe = disc.mass * GRAVITY * height
    return ke + pe


def body_log(scene: WorldScene, body: Disc) -> dict:
    return {
        "x": round(body.x, 6),
        "y": round(body.y, 6),
        "z": round(body.z, 6),
        "kind": body.kind,
        "vx": round(body.vx, 6),
        "vy": round(body.vy, 6),
        "r": round(body.radius, 6),
        "attached": body.attached,
        "holder": body.holder,
        "scaler": body.scaler,
        "mass": round(body.mass, 4),
        "frozen": body.frozen,
        "sides": body.sides,
        "angle": round(body.angle, 6),
        "tilt": round(body.tilt, 6),
        "size_locked": body.size_locked,
        "axes_on": body.axes_on,
        "energy": round(disc_energy(scene, body), 8),
    }


def scene_to_log(scene: WorldScene) -> dict:
    """One row for a take. If it is not in a take, it did not happen."""
    bodies = [body_log(scene, body) for body in scene.bodies]
    if bodies:
        first = dict(bodies[0])
    else:
        first = {
            "x": 0.0,
            "y": 0.0,
            "z": 0.0,
            "kind": "",
            "vx": 0.0,
            "vy": 0.0,
            "r": 0.0,
            "attached": False,
            "holder": "",
            "scaler": "",
            "mass": 0.0,
            "frozen": False,
            "sides": 0,
            "angle": 0.0,
            "tilt": 0.0,
            "size_locked": False,
            "axes_on": False,
            "energy": 0.0,
        }
    first["bodies"] = bodies
    first["verb"] = scene.last_verb
    first["gravity"] = scene.gravity
    return first


def step_scene(scene: WorldScene, dt: float) -> None:
    """Semi-implicit Euler. g on free bodies; kinematic while held."""
    h = min(0.05, max(0.0, float(dt)))
    if h <= 0:
        return
    total = 0.0
    wall = time.perf_counter()
    for body in scene.bodies:
        if body.attached:
            gap = wall - body._pointer_wall if body._pointer_wall >= 0 else 0.0
            if HITCH_GAP < gap <= HITCH_HOLD:
                lo = scene._touch_radius(body)
                hi = 1.0 - lo
                body.x = min(hi, max(lo, body.x + body._hitch_vx * h))
                body.y = min(hi, max(lo, body.y + body._hitch_vy * h))
            if body.frozen:
                body.vx = 0.0
                body.vy = 0.0
            total += disc_energy(scene, body)
            continue
        if body.frozen:
            body.vx = 0.0
            body.vy = 0.0
            total += disc_energy(scene, body)
            continue
        scene._hit = body
        if scene.gravity:
            body.vy += GRAVITY * h
        body.x += body.vx * h
        body.y += body.vy * h
        bounce_disc(scene)
        total += disc_energy(scene, body)
    collide_pairs(scene)
    scene._hit = None
    scene.last_energy = total


def bounce_disc(scene: WorldScene) -> None:
    # Rest on the silhouette. A near ball is drawn larger than
    # radius; parking on the solid radius buried it in the floor.
    lo = scene._touch_radius(scene.disc)
    hi = 1.0 - lo
    if scene.disc.x < lo:
        scene.disc.x = lo
        scene.disc.vx = abs(scene.disc.vx) * RESTITUTION
    elif scene.disc.x > hi:
        scene.disc.x = hi
        scene.disc.vx = -abs(scene.disc.vx) * RESTITUTION
    if scene.disc.y < lo:
        scene.disc.y = lo
        scene.disc.vy = abs(scene.disc.vy) * RESTITUTION
    elif scene.disc.y > hi:
        scene.disc.y = hi
        outgoing = abs(scene.disc.vy) * RESTITUTION
        # Floor rest: a place that has landed must sit, not jitter.
        if scene.disc.vy > 0 and outgoing < REST_SPEED:
            scene.disc.vy = 0.0
        else:
            scene.disc.vy = -outgoing


def collide_pairs(scene: WorldScene) -> None:
    """Circle–circle on circumradius. Held bodies stay put; free ones yield."""
    n = len(scene.bodies)
    for i in range(n):
        a = scene.bodies[i]
        ra = scene._touch_radius(a)
        for j in range(i + 1, n):
            b = scene.bodies[j]
            rb = scene._touch_radius(b)
            dx = b.x - a.x
            dy = b.y - a.y
            dist = math.hypot(dx, dy)
            min_d = ra + rb
            if dist >= min_d:
                continue
            if dist < 1e-9:
                dx, dy, dist = 0.01, 0.0, 0.01
            nx = dx / dist
            ny = dy / dist
            overlap = min_d - dist
            a_held = a.attached or a.frozen
            b_held = b.attached or b.frozen
            if a_held and b_held:
                continue
            if a_held:
                b.x += nx * overlap
                b.y += ny * overlap
            elif b_held:
                a.x -= nx * overlap
                a.y -= ny * overlap
            else:
                a.x -= nx * overlap * 0.5
                a.y -= ny * overlap * 0.5
                b.x += nx * overlap * 0.5
                b.y += ny * overlap * 0.5
            rvx = b.vx - a.vx
            rvy = b.vy - a.vy
            vn = rvx * nx + rvy * ny
            if vn >= 0:
                continue
            impulse = -(1.0 + RESTITUTION) * vn
            if a_held:
                b.vx += impulse * nx
                b.vy += impulse * ny
            elif b_held:
                a.vx -= impulse * nx
                a.vy -= impulse * ny
            else:
                ma = max(a.mass, 1e-6)
                mb = max(b.mass, 1e-6)
                j_imp = impulse / (1.0 / ma + 1.0 / mb)
                a.vx -= (j_imp / ma) * nx
                a.vy -= (j_imp / ma) * ny
                b.vx += (j_imp / mb) * nx
                b.vy += (j_imp / mb) * ny
            scene._hit = b if not b_held else a
            bounce_disc(scene)
            scene._hit = a if not a_held else b
            bounce_disc(scene)
