"""Tests for JPL DE440s SPK segment caching, invalidation, and exact numerical parity."""

from __future__ import annotations

import os
import sys
import types
from pathlib import Path

from arelis.physics import ephem


def test_de440s_pair_cache_reuses_and_matches_uncached_when_present() -> None:
    bsp = ephem.de440s_path()
    if not (bsp.is_file() and bsp.stat().st_size > 10_000_000):
        return

    ephem._SPK_CACHE = None
    jd = 2460000.5
    s1, mode1 = ephem.eval_ephemeris(jd)
    assert mode1 == "JPL DE440s"
    cached_entry = ephem._SPK_CACHE
    assert cached_entry is not None

    s2, mode2 = ephem.eval_ephemeris(jd + 12.5)
    assert mode2 == "JPL DE440s"
    # Second call reuses the exact same cached (kernel, pairs) tuple.
    assert ephem._SPK_CACHE is cached_entry

    kernel, pairs = cached_entry[3], cached_entry[4]
    ref = ephem._eval_de440s_raw(kernel, jd)
    opt = ephem._eval_de440s_raw(kernel, jd, pairs=pairs)
    for name in ("Sun", "Earth", "Moon", "Mars", "Jupiter", "Pluto"):
        assert ref[name].x == opt[name].x
        assert ref[name].y == opt[name].y
        assert ref[name].z == opt[name].z
        assert ref[name].vx == opt[name].vx
        assert ref[name].vy == opt[name].vy
        assert ref[name].vz == opt[name].vz
    assert s1["Earth"].x == ref["Earth"].x
    assert s2["Earth"].x != s1["Earth"].x


def test_spk_cache_invalidates_on_stat_change_and_path_swap(
    tmp_path: Path, monkeypatch
) -> None:
    p1 = tmp_path / "a.bsp"
    p2 = tmp_path / "b.bsp"
    p1.write_bytes(b"1" * 16)
    p2.write_bytes(b"2" * 24)

    opens: list[str] = []

    class _FakeSeg:
        def __init__(self, c: int, t: int) -> None:
            self.center = c
            self.target = t

    class _FakeKernel:
        def __init__(self) -> None:
            self.segments = [_FakeSeg(0, 3), _FakeSeg(3, 399)]

    class _FakeSPK:
        @staticmethod
        def open(path_str: str) -> _FakeKernel:
            opens.append(path_str)
            return _FakeKernel()

    fake_mod = types.ModuleType("jplephem.spk")
    fake_mod.SPK = _FakeSPK  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "jplephem", types.ModuleType("jplephem"))
    monkeypatch.setitem(sys.modules, "jplephem.spk", fake_mod)
    ephem._SPK_CACHE = None

    k1, pairs1 = ephem._open_spk_entry(p1)
    k1_again, pairs1_again = ephem._open_spk_entry(p1)
    assert k1_again is k1 and pairs1_again is pairs1
    assert len(opens) == 1

    # Bump mtime/size on p1 -> must invalidate cache and reopen
    p1.write_bytes(b"1" * 32)
    os.utime(p1, (p1.stat().st_atime + 5, p1.stat().st_mtime + 5))
    k1_new, _ = ephem._open_spk_entry(p1)
    assert k1_new is not k1
    assert len(opens) == 2

    # Different path p2 -> must reopen
    k2, _ = ephem._open_spk_entry(p2)
    assert k2 is not k1_new
    assert len(opens) == 3


def test_precomputed_minor_and_moons_match_elements_and_attitude() -> None:
    import math

    from arelis.physics.attitude import body_frame_ecliptic
    from arelis.physics.constants import AU_M, BODY_BY_NAME, DAY_S, GM_SUN

    jd = 2461234.25
    states = ephem._analytical_planets(jd)
    ephem._eval_minor_and_moons(states, jd)
    dt_days = jd - 2_451_545.0

    for name, (a_au, e, inc, node, arg_p, m0, per_d) in ephem._MINOR_J2000.items():
        x, y, z, vx, vy, vz = ephem._elements_to_state(
            a_au * AU_M,
            e,
            inc,
            node,
            arg_p,
            m0 + (360.0 / per_d) * dt_days,
            GM_SUN,
            jd,
            is_mean_lon=False,
            n_rad_s=(2.0 * math.pi) / (per_d * DAY_S),
        )
        got = states[name]
        rel = math.dist((got.x, got.y, got.z), (x, y, z)) / math.dist((0.0, 0.0, 0.0), (x, y, z))
        assert rel < 1e-11
        rel_v = math.dist((got.vx, got.vy, got.vz), (vx, vy, vz)) / math.dist(
            (0.0, 0.0, 0.0), (vx, vy, vz)
        )
        assert rel_v < 1e-11

    for name, (a_m, e, inc, node, arg_p, m0, per_d) in ephem._MOON_J2000.items():
        if name == "Moon":
            continue
        spec = BODY_BY_NAME[name]
        assert spec.parent is not None
        parent = states[spec.parent]
        pspec = BODY_BY_NAME[spec.parent]
        x, y, z, vx, vy, vz = ephem._elements_to_state(
            a_m,
            e,
            inc,
            node,
            arg_p,
            m0 + (360.0 / per_d) * dt_days,
            pspec.gm + spec.gm,
            jd,
            is_mean_lon=False,
            n_rad_s=(2.0 * math.pi) / (per_d * DAY_S),
        )
        frame = body_frame_ecliptic(spec.parent, jd)
        assert frame is not None
        _fx, _fy, pole = frame
        px, py, pz = pole
        rx, ry, rz = (0.0, 0.0, 1.0) if abs(pz) < 0.9 else (1.0, 0.0, 0.0)
        e1x, e1y, e1z = ry * pz - rz * py, rz * px - rx * pz, rx * py - ry * px
        e1l = math.sqrt(e1x * e1x + e1y * e1y + e1z * e1z)
        e1x, e1y, e1z = e1x / e1l, e1y / e1l, e1z / e1l
        e2x, e2y, e2z = py * e1z - pz * e1y, pz * e1x - px * e1z, px * e1y - py * e1x
        rx_ = x * e1x + y * e2x + z * px
        ry_ = x * e1y + y * e2y + z * py
        rz_ = x * e1z + y * e2z + z * pz
        got = states[name]
        rel = math.dist(
            (got.x - parent.x, got.y - parent.y, got.z - parent.z), (rx_, ry_, rz_)
        ) / math.dist((0.0, 0.0, 0.0), (rx_, ry_, rz_))
        assert rel < 1e-11
