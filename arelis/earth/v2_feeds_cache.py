"""Persistent SQLite HTTP cache with ETag/TTL and daily per-provider budget."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from arelis.earth.v2_feeds_models import PROVIDER_POLICY, _user_agent, default_cache_path


class EarthHttpCache:
    """Thread-safe SQLite HTTP cache with ETag/TTL & daily per-provider budget."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else default_cache_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS http_cache (
                cache_key TEXT PRIMARY KEY,
                provider TEXT NOT NULL,
                url TEXT NOT NULL,
                etag TEXT DEFAULT '',
                last_modified TEXT DEFAULT '',
                fetched_unix REAL NOT NULL,
                ttl_s REAL NOT NULL,
                body BLOB NOT NULL
            )
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS api_budget (
                provider TEXT NOT NULL,
                day TEXT NOT NULL,
                requests INTEGER NOT NULL DEFAULT 0,
                cache_hits INTEGER NOT NULL DEFAULT 0,
                last_status TEXT NOT NULL DEFAULT '',
                last_unix REAL NOT NULL DEFAULT 0,
                PRIMARY KEY (provider, day)
            )
            """
        )
        self._conn.commit()
        self._client = httpx.Client(
            timeout=httpx.Timeout(10.0, connect=5.0),
            follow_redirects=True,
            headers={"User-Agent": _user_agent()},
        )

    def close(self) -> None:
        try:
            self._client.close()
        except Exception:  # fail-soft on external feed/cache I/O or malformed record
            pass
        with self._lock:
            try:
                self._conn.close()
            except Exception:  # fail-soft on external feed/cache I/O or malformed record
                pass

    def _today(self) -> str:
        return datetime.now(UTC).strftime("%Y-%m-%d")

    def _record_budget(
        self,
        provider: str,
        *,
        req_delta: int = 0,
        hit_delta: int = 0,
        status: str = "",
    ) -> None:
        day = self._today()
        now = time.time()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO api_budget (provider, day, requests, cache_hits, last_status, last_unix)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(provider, day) DO UPDATE SET
                    requests = requests + excluded.requests,
                    cache_hits = cache_hits + excluded.cache_hits,
                    last_status = CASE
                        WHEN excluded.last_status != '' THEN excluded.last_status
                        ELSE api_budget.last_status END,
                    last_unix = excluded.last_unix
                """,
                (provider, day, req_delta, hit_delta, status, now),
            )
            self._conn.commit()

    def _requests_today(self, provider: str) -> int:
        day = self._today()
        with self._lock:
            row = self._conn.execute(
                "SELECT requests FROM api_budget WHERE provider = ? AND day = ?",
                (provider, day),
            ).fetchone()
        return int(row[0]) if row else 0

    def get_json(
        self,
        provider: str,
        url: str,
        *,
        cache_key: str | None = None,
        ttl_s: float | None = None,
        allow_network: bool = True,
    ) -> tuple[Any | None, str]:
        """Return (parsed_json_or_none, status_tag).

        Status tags: 'cache', '304', 'live', 'budget_capped', 'stale_cache', 'error'.
        """
        key = cache_key or f"{provider}:{url}"
        max_daily, default_ttl = PROVIDER_POLICY.get(provider, (300, 300.0))
        eff_ttl = float(ttl_s if ttl_s is not None else default_ttl)
        now = time.time()

        with self._lock:
            row = self._conn.execute(
                "SELECT etag, last_modified, fetched_unix, body "
                "FROM http_cache WHERE cache_key = ?",
                (key,),
            ).fetchone()

        cached_etag = ""
        cached_lm = ""
        cached_body: bytes | None = None
        if row is not None:
            cached_etag, cached_lm, fetched_unix, cached_body = row
            if (now - float(fetched_unix)) < eff_ttl:
                self._record_budget(provider, hit_delta=1, status="cache")
                try:
                    return json.loads(cached_body.decode("utf-8")), "cache"
                except Exception:  # fail-soft on external feed/cache I/O or malformed record
                    cached_body = None

        if not allow_network:
            if cached_body is not None:
                self._record_budget(provider, hit_delta=1, status="stale_cache")
                return json.loads(cached_body.decode("utf-8")), "stale_cache"
            return None, "offline"

        # Enforce daily request budget
        if self._requests_today(provider) >= max_daily:
            self._record_budget(provider, hit_delta=1 if cached_body else 0, status="budget_capped")
            if cached_body is not None:
                try:
                    return json.loads(cached_body.decode("utf-8")), "budget_capped"
                except Exception:  # fail-soft on external feed/cache I/O or malformed record
                    return None, "budget_capped"
            return None, "budget_capped"

        headers: dict[str, str] = {}
        if cached_etag:
            headers["If-None-Match"] = cached_etag
        if cached_lm:
            headers["If-Modified-Since"] = cached_lm

        try:
            resp = self._client.get(url, headers=headers)
        except Exception as exc:
            self._record_budget(provider, req_delta=1, status=f"err:{type(exc).__name__}")
            if cached_body is not None:
                try:
                    return json.loads(cached_body.decode("utf-8")), "stale_cache"
                except Exception:  # fail-soft on external feed/cache I/O or malformed record
                    pass
            return None, "error"

        if resp.status_code == 304 and cached_body is not None:
            with self._lock:
                self._conn.execute(
                    "UPDATE http_cache SET fetched_unix = ?, ttl_s = ? WHERE cache_key = ?",
                    (now, eff_ttl, key),
                )
                self._conn.commit()
            self._record_budget(provider, req_delta=1, hit_delta=1, status="304")
            try:
                return json.loads(cached_body.decode("utf-8")), "304"
            except Exception:  # fail-soft on external feed/cache I/O or malformed record
                return None, "error"

        if resp.status_code != 200:
            self._record_budget(provider, req_delta=1, status=f"http_{resp.status_code}")
            if cached_body is not None:
                try:
                    return json.loads(cached_body.decode("utf-8")), "stale_cache"
                except Exception:  # fail-soft on external feed/cache I/O or malformed record
                    pass
            return None, f"http_{resp.status_code}"

        raw = resp.content
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception:  # fail-soft on external feed/cache I/O or malformed record
            self._record_budget(provider, req_delta=1, status="bad_json")
            return None, "bad_json"

        etag = resp.headers.get("ETag") or ""
        lm = resp.headers.get("Last-Modified") or ""
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO http_cache
                    (cache_key, provider, url, etag, last_modified, fetched_unix, ttl_s, body)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    etag = excluded.etag,
                    last_modified = excluded.last_modified,
                    fetched_unix = excluded.fetched_unix,
                    ttl_s = excluded.ttl_s,
                    body = excluded.body
                """,
                (key, provider, url, etag, lm, now, eff_ttl, raw),
            )
            self._conn.commit()
        self._record_budget(provider, req_delta=1, status="live")
        return parsed, "live"

    def budget_summary(self) -> dict[str, Any]:
        day = self._today()
        with self._lock:
            rows = self._conn.execute(
                "SELECT provider, requests, cache_hits, last_status, last_unix "
                "FROM api_budget WHERE day = ?",
                (day,),
            ).fetchall()
            cache_entries = int(self._conn.execute("SELECT COUNT(*) FROM http_cache").fetchone()[0])
        total_req = 0
        total_hits = 0
        providers: list[dict[str, Any]] = []
        for prov, reqs, hits, status, last_u in rows:
            total_req += int(reqs)
            total_hits += int(hits)
            cap, ttl = PROVIDER_POLICY.get(prov, (300, 300.0))
            providers.append(
                {
                    "provider": prov,
                    "requests": int(reqs),
                    "limit": cap,
                    "cacheHits": int(hits),
                    "status": str(status),
                    "ttlSec": int(ttl),
                    "lastUnix": float(last_u),
                }
            )
        total_ops = total_req + total_hits
        hit_pct = round(100.0 * total_hits / total_ops) if total_ops > 0 else 100
        return {
            "requestsToday": total_req,
            "cacheHits": total_hits,
            "hitPct": hit_pct,
            "cacheEntries": cache_entries,
            "providers": providers,
        }
