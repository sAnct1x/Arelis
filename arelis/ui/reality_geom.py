"""Custom Qt Quick 3D geometries for Reality v2 Solar System.

Registers ``StarfieldGeometry``, ``OrbitCurvesGeometry``, ``SaturnRingGeometry``,
and ``EclipticGridGeometry`` under QML module ``Arelis.Reality 1.0``.
"""

from __future__ import annotations

import math
import struct
from typing import Any

import numpy as np
from PySide6.QtCore import QByteArray
from PySide6.QtGui import QVector3D
from PySide6.QtQuick3D import QQuick3DGeometry

_A = QQuick3DGeometry.Attribute
_REGISTERED = False


def register_reality_qml_types() -> None:
    """Register Arelis.Reality 1.0 geometry types once for QQuickView."""
    global _REGISTERED
    if _REGISTERED:
        return
    from PySide6.QtQml import qmlRegisterType

    qmlRegisterType(StarfieldGeometry, "Arelis.Reality", 1, 0, "StarfieldGeometry")
    qmlRegisterType(OrbitCurvesGeometry, "Arelis.Reality", 1, 0, "OrbitCurvesGeometry")
    qmlRegisterType(SaturnRingGeometry, "Arelis.Reality", 1, 0, "SaturnRingGeometry")
    qmlRegisterType(EclipticGridGeometry, "Arelis.Reality", 1, 0, "EclipticGridGeometry")
    qmlRegisterType(EarthBuildingsGeometry, "Arelis.Reality", 1, 0, "EarthBuildingsGeometry")
    qmlRegisterType(EarthSphereGeometry, "Arelis.Reality", 1, 0, "EarthSphereGeometry")
    _REGISTERED = True


class StarfieldGeometry(QQuick3DGeometry):
    """Real-sky billboard quad starfield on a large celestial sphere.

    Layout per vertex (float32 x 11 = 44 bytes):
      Position(3) + TexCoord0(2: quad corner -1..1) + TexCoord1(2: px_size, 0) + Color(4)
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._radius = 50_000.0
        self.rebuild()

    def rebuild(self, *, background_count: int = 4400) -> None:
        from arelis.physics.starfield import build_starfield

        dirs, colors, sizes = build_starfield(background_count=background_count)
        n = len(dirs)
        if n == 0:
            self.clear()
            return

        # Convert ECLIPJ2000 (x, y, z) -> QtQuick3D Y-up (x, z, -y) so ecliptic lies on XZ plane
        sx = dirs[:, 0] * self._radius
        sy = dirs[:, 2] * self._radius
        sz = -dirs[:, 1] * self._radius

        corners = np.array([[-1.0, -1.0], [1.0, -1.0], [1.0, 1.0], [-1.0, 1.0]], dtype=np.float32)
        verts = np.empty((n, 4, 11), dtype=np.float32)
        verts[:, :, 0] = sx[:, None] + corners[None, :, 0] * 0.01
        verts[:, :, 1] = sy[:, None] + corners[None, :, 1] * 0.01
        verts[:, :, 2] = sz[:, None]
        verts[:, :, 3:5] = corners[None, :, :]
        verts[:, :, 5] = sizes[:, None]
        verts[:, :, 6] = 0.0
        verts[:, :, 7:10] = colors[:, None, :]
        verts[:, :, 10] = 1.0

        base = (np.arange(n, dtype=np.uint32) * 4)[:, None]
        tri = np.array([0, 1, 2, 0, 2, 3], dtype=np.uint32)[None, :]
        indices = (base + tri).reshape(-1)

        self.clear()
        self.setPrimitiveType(QQuick3DGeometry.PrimitiveType.Triangles)
        self.setStride(11 * 4)
        self.addAttribute(_A.PositionSemantic, 0, _A.F32Type)
        self.addAttribute(_A.TexCoord0Semantic, 3 * 4, _A.F32Type)
        self.addAttribute(_A.TexCoord1Semantic, 5 * 4, _A.F32Type)
        self.addAttribute(_A.ColorSemantic, 7 * 4, _A.F32Type)
        self.addAttribute(_A.IndexSemantic, 0, _A.U32Type)
        self.setVertexData(QByteArray(verts.tobytes()))
        self.setIndexData(QByteArray(indices.tobytes()))
        r = float(self._radius)
        self.setBounds(QVector3D(-r, -r, -r), QVector3D(r, r, r))
        self.update()


class OrbitCurvesGeometry(QQuick3DGeometry):
    """Single-draw-call 3D line geometry for orbital ellipses and sandbox trails.

    Vertex format: Position(3) + Color(4) = 7 float32 = 28 bytes.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.set_segments(np.zeros((0, 7), dtype=np.float32))

    def set_segments(self, verts: np.ndarray) -> None:
        """Upload line-list vertex buffer of shape ``(2*M, 7)`` float32."""
        self.clear()
        self.setPrimitiveType(QQuick3DGeometry.PrimitiveType.Lines)
        self.setStride(7 * 4)
        self.addAttribute(_A.PositionSemantic, 0, _A.F32Type)
        self.addAttribute(_A.ColorSemantic, 3 * 4, _A.F32Type)
        if verts is None or len(verts) < 2:
            self.setVertexData(QByteArray())
            self.setBounds(QVector3D(-1.0, -1.0, -1.0), QVector3D(1.0, 1.0, 1.0))
            self.update()
            return
        arr = np.ascontiguousarray(verts, dtype=np.float32)
        self.setVertexData(QByteArray(arr.tobytes()))
        mins = arr[:, :3].min(axis=0)
        maxs = arr[:, :3].max(axis=0)
        self.setBounds(
            QVector3D(float(mins[0]), float(mins[1]), float(mins[2])),
            QVector3D(float(maxs[0]), float(maxs[1]), float(maxs[2])),
        )
        self.update()


class SaturnRingGeometry(QQuick3DGeometry):
    """Annular disc mesh in XZ plane with radial UV0.x in [0..1]."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.rebuild()

    def rebuild(
        self,
        *,
        inner_ratio: float = 1.282,
        outer_ratio: float = 2.349,
        segments: int = 128,
    ) -> None:
        segs = max(24, int(segments))
        # Position(3) + Normal(3) + UV0(2) = 8 floats = 32 bytes
        # Build double-sided ring (top + bottom) so culling never hides underside.
        verts: list[float] = []
        idxs: list[int] = []
        for side, ny in ((0, 1.0), (1, -1.0)):
            base_v = side * (segs + 1) * 2
            for i in range(segs + 1):
                ang = (2.0 * math.pi * i) / segs
                c = math.cos(ang)
                s = math.sin(ang)
                v_tex = i / segs
                verts.extend([inner_ratio * c, 0.0, inner_ratio * s, 0.0, ny, 0.0, 0.0, v_tex])
                verts.extend([outer_ratio * c, 0.0, outer_ratio * s, 0.0, ny, 0.0, 1.0, v_tex])
            for i in range(segs):
                a = base_v + 2 * i
                b = a + 1
                c_i = a + 2
                d = a + 3
                if side == 0:
                    idxs.extend([a, b, c_i, b, d, c_i])
                else:
                    idxs.extend([a, c_i, b, b, c_i, d])

        v_bytes = struct.pack(f"<{len(verts)}f", *verts)
        i_bytes = struct.pack(f"<{len(idxs)}I", *idxs)
        self.clear()
        self.setPrimitiveType(QQuick3DGeometry.PrimitiveType.Triangles)
        self.setStride(8 * 4)
        self.addAttribute(_A.PositionSemantic, 0, _A.F32Type)
        self.addAttribute(_A.NormalSemantic, 3 * 4, _A.F32Type)
        self.addAttribute(_A.TexCoord0Semantic, 6 * 4, _A.F32Type)
        self.addAttribute(_A.IndexSemantic, 0, _A.U32Type)
        self.setVertexData(QByteArray(v_bytes))
        self.setIndexData(QByteArray(i_bytes))
        r = float(outer_ratio)
        self.setBounds(QVector3D(-r, -0.05, -r), QVector3D(r, 0.05, r))
        self.update()


class EclipticGridGeometry(QQuick3DGeometry):
    """Subtle polar ecliptic reference grid (AU rings + radial spokes)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.rebuild(scale_au=100.0)

    def rebuild(
        self,
        *,
        scale_au: float = 100.0,
        origin_scene: tuple[float, float, float] = (0.0, 0.0, 0.0),
    ) -> None:
        ox, oy, oz = origin_scene
        radii_au = (1.0, 2.0, 5.0, 10.0, 20.0, 30.0, 40.0)
        segs = 96
        rows: list[list[float]] = []
        col_ring = (0.48, 0.42, 0.72, 0.18)
        col_spoke = (0.48, 0.42, 0.72, 0.12)

        for r_au in radii_au:
            r = r_au * scale_au
            for i in range(segs):
                a0 = (2.0 * math.pi * i) / segs
                a1 = (2.0 * math.pi * (i + 1)) / segs
                rows.append([ox + r * math.cos(a0), oy, oz - r * math.sin(a0), *col_ring])
                rows.append([ox + r * math.cos(a1), oy, oz - r * math.sin(a1), *col_ring])

        max_r = radii_au[-1] * scale_au
        for k in range(12):
            ang = (2.0 * math.pi * k) / 12.0
            rows.append(
                [
                    ox + 1.0 * scale_au * math.cos(ang),
                    oy,
                    oz - 1.0 * scale_au * math.sin(ang),
                    *col_spoke,
                ]
            )
            rows.append([ox + max_r * math.cos(ang), oy, oz - max_r * math.sin(ang), *col_spoke])

        arr = np.asarray(rows, dtype=np.float32)
        self.clear()
        self.setPrimitiveType(QQuick3DGeometry.PrimitiveType.Lines)
        self.setStride(7 * 4)
        self.addAttribute(_A.PositionSemantic, 0, _A.F32Type)
        self.addAttribute(_A.ColorSemantic, 3 * 4, _A.F32Type)
        self.setVertexData(QByteArray(arr.tobytes()))
        mins = arr[:, :3].min(axis=0)
        maxs = arr[:, :3].max(axis=0)
        self.setBounds(
            QVector3D(float(mins[0]), float(mins[1]) - 1.0, float(mins[2])),
            QVector3D(float(maxs[0]), float(maxs[1]) + 1.0, float(maxs[2])),
        )
        self.update()


class EarthSphereGeometry(QQuick3DGeometry):
    """High-precision 256x128 UV sphere (R=500) for Earth Zone V2.

    Qt Quick 3D's built-in #Sphere has only 32 segments, giving a 30.7 km chord
    sagitta on an Earth-scale sphere so street-level zooms (<15 km) hover far
    above the flat triangle faces. A 256x128 indexed sphere cuts sagitta 64x
    to ~0.48 km while rendering in a single <0.1 ms draw call.

    Vertex format: Position(3) + Normal(3) + TexCoord0(2) = 8 float32 = 32 bytes.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._build(radius=500.0, lon_segs=256, lat_segs=128)

    def _build(self, *, radius: float, lon_segs: int, lat_segs: int) -> None:
        self.clear()
        self.setPrimitiveType(QQuick3DGeometry.PrimitiveType.Triangles)
        self.setStride(8 * 4)
        self.addAttribute(_A.PositionSemantic, 0, _A.F32Type)
        self.addAttribute(_A.NormalSemantic, 3 * 4, _A.F32Type)
        self.addAttribute(_A.TexCoord0Semantic, 6 * 4, _A.F32Type)
        self.addAttribute(_A.IndexSemantic, 0, _A.U32Type)

        # lat in [-pi/2, +pi/2], lon in [-pi, +pi] matching earth_globe.frag
        lats = np.linspace(-0.5 * math.pi, 0.5 * math.pi, lat_segs + 1, dtype=np.float32)
        lons = np.linspace(-math.pi, math.pi, lon_segs + 1, dtype=np.float32)
        lon_g, lat_g = np.meshgrid(lons, lats)
        cl = np.cos(lat_g)
        nx = cl * np.sin(lon_g)
        ny = np.sin(lat_g)
        nz = cl * np.cos(lon_g)

        u = (lon_g / (2.0 * math.pi)) + 0.5
        v = (lat_g / math.pi) + 0.5

        verts = np.stack(
            [nx * radius, ny * radius, nz * radius, nx, ny, nz, u, v], axis=-1
        ).reshape(-1, 8)
        verts = np.ascontiguousarray(verts, dtype=np.float32)

        cols = lon_segs + 1
        r = np.arange(lat_segs, dtype=np.uint32)
        c = np.arange(lon_segs, dtype=np.uint32)
        cc, rr = np.meshgrid(c, r)
        i00 = rr * cols + cc
        i10 = i00 + 1
        i01 = i00 + cols
        i11 = i01 + 1
        indices = np.stack([i00, i10, i11, i00, i11, i01], axis=-1).reshape(-1)
        indices = np.ascontiguousarray(indices, dtype=np.uint32)

        self.setVertexData(QByteArray(verts.tobytes()))
        self.setIndexData(QByteArray(indices.tobytes()))
        self.setBounds(
            QVector3D(-radius, -radius, -radius),
            QVector3D(radius, radius, radius),
        )
        self.update()


class EarthBuildingsGeometry(QQuick3DGeometry):
    """Single-draw-call GPU 3D extruded OSM buildings on the Earth sphere.

    Vertex format: Position(3) + Normal(3) + Color(3) = 9 float32 = 36 bytes.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.set_triangles(np.zeros((0, 9), dtype=np.float32))

    def set_triangles(self, verts: np.ndarray) -> None:
        self.clear()
        self.setPrimitiveType(QQuick3DGeometry.PrimitiveType.Triangles)
        self.setStride(9 * 4)
        self.addAttribute(_A.PositionSemantic, 0, _A.F32Type)
        self.addAttribute(_A.NormalSemantic, 3 * 4, _A.F32Type)
        self.addAttribute(_A.ColorSemantic, 6 * 4, _A.F32Type)
        if verts is None or len(verts) < 3:
            self.setVertexData(QByteArray())
            self.setBounds(QVector3D(-1.0, -1.0, -1.0), QVector3D(1.0, 1.0, 1.0))
            self.update()
            return
        arr = np.ascontiguousarray(verts, dtype=np.float32)
        self.setVertexData(QByteArray(arr.tobytes()))
        mins = arr[:, :3].min(axis=0)
        maxs = arr[:, :3].max(axis=0)
        self.setBounds(
            QVector3D(float(mins[0]), float(mins[1]), float(mins[2])),
            QVector3D(float(maxs[0]), float(maxs[1]), float(maxs[2])),
        )
        self.update()


def build_orbit_line_buffer(
    orbits: list[dict[str, Any]],
) -> np.ndarray:
    """Pack orbit polylines with smooth tail-to-head alpha gradient into ``(2*M, 7)`` float32."""
    chunks: list[np.ndarray] = []
    for item in orbits:
        pts = item.get("points")
        if pts is None or len(pts) < 2:
            continue
        r, g, b, a_max = item.get("color", (0.65, 0.72, 0.95, 0.55))
        n = len(pts)
        p_arr = np.asarray(pts, dtype=np.float32)
        # Segment pairs (p[i], p[i+1])
        m = n - 1
        seg = np.empty((m * 2, 7), dtype=np.float32)
        alphas = np.linspace(a_max * 0.14, a_max, n, dtype=np.float32)
        seg[0::2, :3] = p_arr[:-1]
        seg[1::2, :3] = p_arr[1:]
        seg[0::2, 3] = r
        seg[0::2, 4] = g
        seg[0::2, 5] = b
        seg[0::2, 6] = alphas[:-1]
        seg[1::2, 3] = r
        seg[1::2, 4] = g
        seg[1::2, 5] = b
        seg[1::2, 6] = alphas[1:]
        chunks.append(seg)
    if not chunks:
        return np.zeros((0, 7), dtype=np.float32)
    return np.concatenate(chunks, axis=0)
