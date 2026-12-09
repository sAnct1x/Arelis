"""Earth Zone V2: real SQLite telemetry DVR (record/scrub/rewind) + ffmpeg MP4 capture."""

from __future__ import annotations

import glob
import json
import os
import shutil
import sqlite3
import subprocess
import threading
import time
import zlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from arelis.earth.v2_feeds import EarthEntity


def default_dvr_path() -> Path:
    from arelis.paths import user_data_dir

    p = user_data_dir() / "reality" / "earth_dvr.sqlite"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def default_video_dir() -> Path:
    from arelis.paths import outputs_dir

    p = outputs_dir() / "reality"
    p.mkdir(parents=True, exist_ok=True)
    return p


def find_ffmpeg() -> str | None:
    """Locate ffmpeg on PATH or standard Windows/WinGet locations."""
    hit = shutil.which("ffmpeg")
    if hit:
        return hit
    candidates = [
        r"C:\ffmpeg\bin\ffmpeg.exe",
        r"C:\ProgramData\chocolatey\bin\ffmpeg.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Packages\*ffmpeg*\**\ffmpeg.exe"),
        r"C:\Program Files\ffmpeg\bin\ffmpeg.exe",
    ]
    for pat in candidates:
        hits = glob.glob(pat, recursive=True)
        if hits:
            return hits[0]
    return None


# ---------------------------------------------------------------------------
# SQLite Telemetry DVR
# ---------------------------------------------------------------------------


class EarthDvrRecorder:
    """Continuous SQLite telemetry recorder & smooth interpolated playback engine."""

    def __init__(self, db_path: Path | None = None, *, sample_interval_s: float = 2.0) -> None:
        self.db_path = Path(db_path) if db_path is not None else default_dvr_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.sample_interval_s = max(0.25, float(sample_interval_s))
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                started_unix REAL NOT NULL,
                ended_unix REAL NOT NULL,
                frame_count INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS frames (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id INTEGER NOT NULL,
                unix_s REAL NOT NULL,
                payload BLOB NOT NULL
            )
            """
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_frames_session_time ON frames(session_id, unix_s)"
        )
        self._conn.commit()
        self._active_session_id: int | None = None
        self._last_record_unix: float = 0.0

    def close(self) -> None:
        self.stop_session()
        with self._lock:
            try:
                self._conn.close()
            except Exception:  # best-effort DVR/ffmpeg process cleanup
                pass

    @property
    def recording(self) -> bool:
        return self._active_session_id is not None

    @property
    def active_session_id(self) -> int | None:
        return self._active_session_id

    def start_session(self, name: str = "", *, unix_s: float | None = None) -> int:
        now = float(unix_s if unix_s is not None else time.time())
        label = (name or "").strip() or datetime.fromtimestamp(now, tz=UTC).strftime(
            "Earth %Y-%m-%d %H:%M UTC"
        )
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO sessions (name, started_unix, ended_unix, frame_count) "
                "VALUES (?, ?, ?, 0)",
                (label, now, now),
            )
            self._conn.commit()
            sid = int(cur.lastrowid)
            self._active_session_id = sid
            self._last_record_unix = 0.0
            return sid

    def stop_session(self) -> int | None:
        with self._lock:
            sid = self._active_session_id
            self._active_session_id = None
            return sid

    def record_frame(
        self,
        unix_s: float,
        entities: list[EarthEntity],
        *,
        force: bool = False,
    ) -> bool:
        """Persist a compressed snapshot of real entities if due."""
        sid = self._active_session_id
        if sid is None:
            return False
        if (
            not force
            and self._last_record_unix > 0.0
            and (unix_s - self._last_record_unix) < self.sample_interval_s
        ):
            return False
        compact = [e.to_compact() for e in entities]
        raw = json.dumps(compact, separators=(",", ":")).encode("utf-8")
        blob = zlib.compress(raw, level=4)
        with self._lock:
            if self._active_session_id != sid:
                return False
            self._conn.execute(
                "INSERT INTO frames (session_id, unix_s, payload) VALUES (?, ?, ?)",
                (sid, float(unix_s), blob),
            )
            self._conn.execute(
                "UPDATE sessions SET ended_unix = MAX(ended_unix, ?), "
                "frame_count = frame_count + 1 WHERE id = ?",
                (float(unix_s), sid),
            )
            self._conn.commit()
            self._last_record_unix = float(unix_s)
        return True

    def list_sessions(self, limit: int = 25) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, name, started_unix, ended_unix, frame_count
                FROM sessions
                WHERE frame_count > 0
                ORDER BY id DESC
                LIMIT ?
                """,
                (int(limit),),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for sid, name, start_u, end_u, count in rows:
            dur = max(0.0, float(end_u) - float(start_u))
            out.append(
                {
                    "id": int(sid),
                    "name": str(name),
                    "startedUnix": float(start_u),
                    "endedUnix": float(end_u),
                    "durationSec": round(dur, 1),
                    "frameCount": int(count),
                }
            )
        return out

    def session_bounds(self, session_id: int) -> tuple[float, float] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT MIN(unix_s), MAX(unix_s) FROM frames WHERE session_id = ?",
                (int(session_id),),
            ).fetchone()
        if not row or row[0] is None or row[1] is None:
            return None
        return (float(row[0]), float(row[1]))

    @staticmethod
    def _decode_frame(blob: bytes) -> list[EarthEntity]:
        raw = zlib.decompress(blob)
        rows = json.loads(raw.decode("utf-8"))
        return [EarthEntity.from_compact(r) for r in rows if isinstance(r, dict)]

    def entities_at(self, session_id: int, unix_s: float) -> list[EarthEntity]:
        """Return smoothly interpolated entities at unix_s from a recorded session."""
        with self._lock:
            prev_row = self._conn.execute(
                "SELECT unix_s, payload FROM frames "
                "WHERE session_id = ? AND unix_s <= ? ORDER BY unix_s DESC LIMIT 1",
                (int(session_id), float(unix_s)),
            ).fetchone()
            next_row = self._conn.execute(
                "SELECT unix_s, payload FROM frames "
                "WHERE session_id = ? AND unix_s >= ? ORDER BY unix_s ASC LIMIT 1",
                (int(session_id), float(unix_s)),
            ).fetchone()

        if prev_row is None and next_row is None:
            return []
        if prev_row is None:
            return self._decode_frame(next_row[1])
        if next_row is None or prev_row[0] == next_row[0]:
            return self._decode_frame(prev_row[1])

        t0, b0 = float(prev_row[0]), prev_row[1]
        t1, b1 = float(next_row[0]), next_row[1]
        alpha = max(0.0, min(1.0, (unix_s - t0) / max(1e-6, t1 - t0)))
        e0 = self._decode_frame(b0)
        e1_map = {e.id: e for e in self._decode_frame(b1)}
        out: list[EarthEntity] = []
        for a in e0:
            b = e1_map.get(a.id)
            if b is None:
                out.append(a)
                continue
            # Shortest-arc longitude interpolation
            dlon = ((b.lon - a.lon + 540.0) % 360.0) - 180.0
            lon = ((a.lon + dlon * alpha + 540.0) % 360.0) - 180.0
            lat = a.lat + (b.lat - a.lat) * alpha
            alt = a.alt_m + (b.alt_m - a.alt_m) * alpha
            out.append(
                EarthEntity(
                    id=a.id,
                    layer=a.layer,
                    name=a.name,
                    lat=lat,
                    lon=lon,
                    alt_m=alt,
                    speed_mps=a.speed_mps + (b.speed_mps - a.speed_mps) * alpha,
                    heading_deg=b.heading_deg if alpha > 0.5 else a.heading_deg,
                    magnitude=a.magnitude,
                    source=a.source,
                    timestamp=unix_s,
                    meta=a.meta,
                )
            )
        return out

    def entity_trail(
        self,
        session_id: int,
        entity_id: str,
        *,
        up_to_unix: float | None = None,
        max_points: int = 120,
    ) -> list[tuple[float, float, float]]:
        """Extract historical (lat, lon, alt_m) track for one entity in a session."""
        with self._lock:
            if up_to_unix is not None:
                rows = self._conn.execute(
                    "SELECT payload FROM frames "
                    "WHERE session_id = ? AND unix_s <= ? ORDER BY unix_s ASC",
                    (int(session_id), float(up_to_unix)),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT payload FROM frames WHERE session_id = ? ORDER BY unix_s ASC",
                    (int(session_id),),
                ).fetchall()
        pts: list[tuple[float, float, float]] = []
        for (blob,) in rows:
            for e in self._decode_frame(blob):
                if e.id == entity_id:
                    pts.append((e.lat, e.lon, e.alt_m))
                    break
        if len(pts) > max_points:
            step = max(1, len(pts) // max_points)
            pts = [*pts[::step], pts[-1]]
        return pts


# ---------------------------------------------------------------------------
# One-Click ffmpeg MP4 Viewport Capture
# ---------------------------------------------------------------------------


class EarthVideoRecorder:
    """Pipes live QQuickView RGBA frames directly into ffmpeg H.264 MP4."""

    def __init__(self, output_dir: Path | None = None, *, fps: int = 30) -> None:
        self.output_dir = Path(output_dir) if output_dir is not None else default_video_dir()
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.fps = max(10, min(60, int(fps)))
        self._proc: subprocess.Popen[bytes] | None = None
        self._width: int = 0
        self._height: int = 0
        self._path: Path | None = None
        self._started_unix: float = 0.0
        self._frame_count: int = 0

    @property
    def active(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    @property
    def output_path(self) -> Path | None:
        return self._path

    @property
    def elapsed_s(self) -> float:
        return max(0.0, time.time() - self._started_unix) if self.active else 0.0

    def start(self, width: int, height: int, *, stem: str = "earth") -> Path:
        ffmpeg = find_ffmpeg()
        if not ffmpeg:
            raise RuntimeError("ffmpeg not found on PATH or WinGet packages")
        # H.264 yuv420p requires even width & height
        w = max(64, int(width) - (int(width) % 2))
        h = max(64, int(height) - (int(height) % 2))
        stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        out = self.output_dir / f"{stem}_{stamp}.mp4"
        cmd = [
            ffmpeg,
            "-y",
            "-loglevel",
            "error",
            "-f",
            "rawvideo",
            "-vcodec",
            "rawvideo",
            "-pix_fmt",
            "rgba",
            "-s",
            f"{w}x{h}",
            "-r",
            str(self.fps),
            "-i",
            "-",
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(out),
        ]
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            creationflags=creationflags,
        )
        self._width = w
        self._height = h
        self._path = out
        self._started_unix = time.time()
        self._frame_count = 0
        return out

    def write_qimage(self, image: Any) -> bool:
        if not self.active or self._proc is None or self._proc.stdin is None:
            return False
        try:
            from PySide6.QtCore import Qt
            from PySide6.QtGui import QImage

            img = image
            if img.width() != self._width or img.height() != self._height:
                img = img.scaled(
                    self._width,
                    self._height,
                    Qt.AspectRatioMode.IgnoreAspectRatio,
                    Qt.TransformationMode.FastTransformation,
                )
            if img.format() != QImage.Format.Format_RGBA8888:
                img = img.convertToFormat(QImage.Format.Format_RGBA8888)
            buf = img.constBits()
            raw = bytes(buf[: self._width * self._height * 4])
            self._proc.stdin.write(raw)
            self._frame_count += 1
            return True
        except Exception:  # best-effort DVR/ffmpeg process cleanup
            self.stop()
            return False

    def stop(self) -> Path | None:
        proc = self._proc
        self._proc = None
        path = self._path
        if proc is not None:
            try:
                if proc.stdin is not None:
                    proc.stdin.close()
                proc.wait(timeout=8.0)
            except Exception:  # best-effort DVR/ffmpeg process cleanup
                try:
                    proc.kill()
                except Exception:  # best-effort DVR/ffmpeg process cleanup
                    pass
        return path
