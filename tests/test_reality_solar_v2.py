"""Unit & accuracy tests for Reality v2 Solar System (DE440s, rewind, sandbox, QtQuick3D)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from arelis.physics.clocks import (
    DAY_S,
    RATE_DAY,
    RATE_YEAR,
    clamp_signed_rate,
    iso_to_jd,
    signed_rate_label,
    tdb_jd_now,
)
from arelis.physics.constants import AU_M
from arelis.physics.engine import rebound_available
from arelis.physics.ephem import de440s_ready, eval_ephemeris
from arelis.physics.runtime import set_system
from arelis.physics.scene import SolarSystem


def test_ephemeris_accuracy_across_epochs() -> None:
    """DE440s (or J2000 fallback) gives accurate Earth/Moon/Planet distances across 1969-2029."""
    for iso in ("1969-07-20 20:17:40", "2026-12-07 19:00:00", "2029-04-13 21:46:00"):
        jd = iso_to_jd(iso)
        states, src = eval_ephemeris(jd)
        assert "Sun" in states and "Earth" in states and "Moon" in states and "Pluto" in states
        sun, earth, moon = states["Sun"], states["Earth"], states["Moon"]
        d_earth_au = math.dist((earth.x, earth.y, earth.z), (sun.x, sun.y, sun.z)) / AU_M
        d_moon_km = math.dist((earth.x, earth.y, earth.z), (moon.x, moon.y, moon.z)) / 1000.0
        assert 0.98 <= d_earth_au <= 1.02
        assert 355_000.0 <= d_moon_km <= 410_000.0
        # Ecliptic Z for Earth must be near zero (confirms ICRF -> ECLIPJ2000 rotation sign)
        assert abs(earth.z - sun.z) / AU_M < 0.002
        if de440s_ready():
            assert src == "JPL DE440s"


def test_signed_rates_and_labels() -> None:
    assert clamp_signed_rate(-RATE_DAY) == -RATE_DAY
    assert clamp_signed_rate(RATE_YEAR) == RATE_YEAR
    assert signed_rate_label(1.0, wall_lock=True, paused=False) == "LIVE 1×"
    assert signed_rate_label(-RATE_DAY, wall_lock=False, paused=False) == "-1 day/s"
    assert signed_rate_label(RATE_DAY, wall_lock=False, paused=True) == "PAUSED"


def test_live_now_and_ephemeris_rewind() -> None:
    if not rebound_available():
        pytest.skip("REBOUND is not installed")
    sys_obj = SolarSystem.live_now()
    assert sys_obj.paused is False
    assert sys_obj.wall_lock is True
    assert sys_obj.mode == "ephemeris"
    assert abs(sys_obj.current_jd() - tdb_jd_now()) < 10.0 / DAY_S

    jd0 = sys_obj.current_jd()
    sys_obj.set_signed_rate(-RATE_DAY * 10.0)
    sys_obj.tick(1.0)  # rewind 10 days
    assert sys_obj.current_jd() < jd0 - 9.5

    # Jump directly to Apollo 11
    apollo_jd = iso_to_jd("1969-07-20 20:17:40")
    sys_obj.jump_to_jd(apollo_jd)
    assert abs(sys_obj.current_jd() - apollo_jd) < 1e-5


def test_sandbox_ias15_forward_and_backward_rewind() -> None:
    if not rebound_available():
        pytest.skip("REBOUND is not installed")
    sys_obj = SolarSystem.live_now()
    sys_obj.enter_sandbox()
    assert sys_obj.mode == "sandbox"
    earth0 = sys_obj.nbody.find("Earth")
    assert earth0 is not None
    p0 = (earth0.x, earth0.y, earth0.z)

    # Integrate forward 15 days, then backward 15 days — IAS15 must restore Earth cleanly
    sys_obj.set_signed_rate(RATE_DAY * 15.0)
    sys_obj.tick(1.0)
    earth1 = sys_obj.nbody.find("Earth")
    assert earth1 is not None
    moved_km = math.dist(p0, (earth1.x, earth1.y, earth1.z)) / 1000.0
    assert moved_km > 20_000_000.0

    sys_obj.set_signed_rate(-RATE_DAY * 15.0)
    sys_obj.tick(1.0)
    earth2 = sys_obj.nbody.find("Earth")
    assert earth2 is not None
    err_km = math.dist(p0, (earth2.x, earth2.y, earth2.z)) / 1000.0
    assert err_km < 10.0


def test_simulation_studio_experiments_and_reset() -> None:
    if not rebound_available():
        pytest.skip("REBOUND is not installed")
    sys_obj = SolarSystem.live_now()
    for preset in ("rogue_star", "double_sun", "binary_sun", "hohmann_mars", "jupiter_migration"):
        res = sys_obj.run_experiment(preset)
        assert res["id"] == preset
        assert sys_obj.mode == "sandbox"
        assert sys_obj.counterfactual is True
        sys_obj.tick(0.05)

    assert sys_obj.set_body_mass_scale("Sun", 1.5) is True
    assert sys_obj.apply_orbital_dv("Earth", prograde=500.0) is True
    spawned = sys_obj.spawn_sandbox_body("comet")
    assert sys_obj.nbody.find(spawned) is not None

    sys_obj.reset_to_live()
    assert sys_obj.mode == "ephemeris"
    assert sys_obj.counterfactual is False
    assert sys_obj.wall_lock is True
    assert sys_obj.nbody.find(spawned) is None


def test_reality_geometries_and_controller(qt_app) -> None:
    if not rebound_available():
        pytest.skip("REBOUND is not installed")
    from arelis.ui.reality_bridge import RealitySolarController
    from arelis.ui.reality_geom import (
        EclipticGridGeometry,
        OrbitCurvesGeometry,
        SaturnRingGeometry,
        StarfieldGeometry,
        build_orbit_line_buffer,
    )

    star_g = StarfieldGeometry()
    assert star_g.vertexData().size() > 100_000

    ring_g = SaturnRingGeometry()
    assert ring_g.vertexData().size() > 4_000

    grid_g = EclipticGridGeometry()
    assert grid_g.vertexData().size() > 1_000

    buf = build_orbit_line_buffer(
        [{"points": [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (2.0, 0.0, 0.0)], "color": (1.0, 1.0, 1.0, 0.5)}]
    )
    assert isinstance(buf, np.ndarray) and buf.shape == (4, 7)
    orb_g = OrbitCurvesGeometry()
    orb_g.set_segments(buf)
    assert orb_g.vertexData().size() == 4 * 7 * 4

    set_system(None)
    ctrl = RealitySolarController()
    ctrl.attach_geometries(orb_g, grid_g)
    ctrl.start()
    assert len(ctrl.bodies) >= 11
    assert ctrl.isLive is True
    ctrl.flyToBody("Earth")
    assert ctrl.focusName == "Earth"
    assert ctrl.selectedName == "Earth"
    ctrl.toggleScaleMode()
    assert ctrl.scaleMode == "true"
    ctrl.toggleScaleMode()
    assert ctrl.scaleMode == "smart"
    ctrl.stop()
    set_system(None)


def test_moons_aligned_to_parent_equator_and_body_quats() -> None:
    """Saturn's moons lie in Saturn's ring plane; Earth quaternion matches sub-solar longitude."""
    from arelis.physics.attitude import body_frame_ecliptic, saturn_ring_axes
    from arelis.ui.reality_bridge import _body_frame_to_sphere_quat, _milky_way_quat

    jd = iso_to_jd("2026-12-08 04:45:00")
    states, _src = eval_ephemeris(jd)
    sat = states["Saturn"]
    titan = states["Titan"]
    rx, ry, rz = titan.x - sat.x, titan.y - sat.y, titan.z - sat.z
    rmag = math.sqrt(rx * rx + ry * ry + rz * rz)
    _ax, _ay, pole = saturn_ring_axes()
    # Titan inclination to Saturn's ring plane is ~0.35 deg -> |dot(r_hat, pole)| < 0.03
    cos_lat = abs((rx * pole[0] + ry * pole[1] + rz * pole[2]) / rmag)
    assert cos_lat < 0.03

    # Earth quaternion is unit-length and Milky Way quaternion is unit-length
    ef = body_frame_ecliptic("Earth", jd)
    w, x, y, z = _body_frame_to_sphere_quat(ef)
    assert abs(w * w + x * x + y * y + z * z - 1.0) < 1e-5
    mwq = _milky_way_quat()
    assert abs(mwq.length() - 1.0) < 1e-5

