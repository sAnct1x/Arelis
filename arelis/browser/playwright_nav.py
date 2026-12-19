"""Playwright navigation, reading, snapshots, wall probing, and wait/settle helpers."""

from __future__ import annotations

from typing import Any

from arelis.browser.driver_types import (
    SETTLE_POLL_S,
    SETTLE_S,
    ActionResult,
    ElementInfo,
    _playwright_fail,
    _same_open_url,
    format_tab_read,
)
from arelis.browser.hold import cooperative_wait
from arelis.browser.playwright_connection import _monotonic, _PlaywrightConnection
from arelis.browser.playwright_js import (
    PAGE_NEEDLES_JS,
    READ_PAGE_JS,
    SETTLE_HAS_RESULT_JS,
    WALL_SIGNALS_JS,
    _page_heading,
)


class _PlaywrightNavigation(_PlaywrightConnection):
    """Page navigation, reading, snapshots, waiting, and history control."""

    async def open_url(self, url: str) -> ActionResult:
        """Show ``url`` in the current tab. Do not spawn a second copy."""
        err = await self._require_page()
        if err:
            return err
        assert self._context is not None
        try:
            page = await self._pick_page(prefer_url=url)
            self._page = page
            current = ""
            try:
                current = str(page.url or "")
            except Exception:
                current = ""
            if not _same_open_url(current, url):
                await page.goto(url, wait_until="domcontentloaded")
                await self.settle()
            await self._poll_leave_login(url)
            await self._present_window()
            title = await page.title()
            heading = await _page_heading(page)
            landed = str(page.url or url)
            from arelis.browser.walls import nav_landed_note

            bits = [f"Opened {landed}"]
            if title:
                bits.append(f"title: {title}")
            if heading:
                bits.append(f"heading: {heading}")
            output = "\n".join(bits)
            note = nav_landed_note(url, landed)
            if note:
                output = f"{output}\n\n{note}"
            return ActionResult(
                ok=True,
                output=output,
                data={
                    "url": landed,
                    "title": title,
                    "heading": heading,
                    "requested_url": url,
                },
            )
        except Exception as exc:
            self._page = None
            return _playwright_fail(exc)

    async def navigate(self, url: str) -> ActionResult:
        err = await self._require_page()
        if err:
            return err
        assert self._page is not None
        try:
            await self._page.goto(url, wait_until="domcontentloaded")
            await self.settle()
            await self._poll_leave_login(url)
            title = await self._page.title()
            landed = str(self._page.url or url)
            from arelis.browser.walls import nav_landed_note

            output = f"Navigated to {landed}"
            note = nav_landed_note(url, landed)
            if note:
                output = f"{output}\n\n{note}"
            return ActionResult(
                ok=True,
                output=output,
                data={"url": landed, "title": title, "requested_url": url},
            )
        except Exception as exc:
            self._page = None
            return _playwright_fail(exc)

    async def probe_wall_signals(self) -> dict[str, Any]:
        err = await self._require_page()
        if err:
            return {}
        assert self._page is not None
        try:
            raw = await self._page.evaluate(WALL_SIGNALS_JS)
        except Exception:
            return {}
        return dict(raw or {}) if isinstance(raw, dict) else {}

    async def snapshot(self, *, max_chars: int = 6000, focus: str = "") -> ActionResult:
        err = await self._require_page()
        if err:
            return err
        assert self._page is not None
        try:
            from arelis.browser.snapshot import (
                SNAPSHOT_COLLECT_JS,
                SNAPSHOT_STAMP_JS,
                rank_snapshot_nodes,
            )

            focus_key = (focus or "").strip().lower()
            raw = await self._page.evaluate(SNAPSHOT_COLLECT_JS, focus_key)
            if isinstance(raw, list):
                heading = ""
                collected = raw
                wall_signals = None
            else:
                heading = str((raw or {}).get("heading") or "").strip()
                collected = list((raw or {}).get("nodes") or [])
                wall_signals = (raw or {}).get("wall_signals")
            nodes = rank_snapshot_nodes(collected)
            if nodes:
                await self._page.evaluate(
                    SNAPSHOT_STAMP_JS,
                    {
                        "focus": focus_key,
                        "pairs": [
                            {"index": n["index"], "ref": n["ref"]} for n in nodes
                        ],
                    },
                )
            self._refs = {
                item["ref"]: ElementInfo(
                    ref=item["ref"],
                    tag=item.get("tag") or "",
                    role=item.get("role") or "",
                    type=item.get("type") or "",
                    name=item.get("name") or "",
                    text=item.get("text") or "",
                    href=item.get("href") or "",
                    autocomplete=item.get("autocomplete") or "",
                    region=str(item.get("region") or ""),
                    state=str(item.get("state") or ""),
                    value=str(item.get("value") or ""),
                )
                for item in nodes
            }
            title = await self._page.title()
            url = self._page.url
            from arelis.browser.snapshot import format_result_lines

            lines = [f"title: {title}", f"url: {url}"]
            if heading:
                lines.append(f"heading: {heading}")
            if self._last_dialog:
                lines.append(f"dialog_dismissed: {self._last_dialog}")
                self._last_dialog = ""
            if (focus or "").strip().lower() == "results":
                results = format_result_lines(self._refs)
                lines.append(results or "results:")
            else:
                lines.append("elements:")
                for info in self._refs.values():
                    lines.append(info.line())
            text = "\n".join(lines)
            if len(text) > max_chars:
                text = text[: max_chars - 20] + "\n…(snapshot truncated)"
            from arelis.browser.hold import set_drive_labels

            set_drive_labels(
                {ref: info.text or info.name for ref, info in self._refs.items()}
            )
            snap_data: dict[str, Any] = {
                "url": url,
                "title": title,
                "refs": list(self._refs),
                "focus": (focus or "").strip().lower(),
            }
            if isinstance(wall_signals, dict):
                snap_data["_wall_signals"] = wall_signals
            return ActionResult(
                ok=True,
                output=text,
                data=snap_data,
            )
        except Exception as exc:
            self._page = None
            return _playwright_fail(exc)

    async def read(self, *, max_chars: int = 3500) -> ActionResult:
        err = await self._require_page()
        if err:
            return err
        assert self._page is not None
        try:
            raw = await self._page.evaluate(READ_PAGE_JS)
            info = raw if isinstance(raw, dict) else {}
            title = str(info.get("title") or "").strip() or await self._page.title()
            url = str(info.get("url") or "").strip() or self._page.url
            heading = str(info.get("heading") or "").strip()
            text = format_tab_read(
                title=title,
                url=url,
                heading=heading,
                body=str(info.get("text") or ""),
                max_chars=max_chars,
            )
            return ActionResult(
                ok=True,
                output=text,
                data={
                    "url": url,
                    "title": title,
                    "heading": heading,
                    "chars": len(text),
                    "untrusted": True,
                },
            )
        except Exception as exc:
            self._page = None
            return _playwright_fail(exc)

    async def wait(
        self,
        seconds: float = 1.0,
        *,
        url: str = "",
        text: str = "",
        heading: str = "",
    ) -> ActionResult:
        err = await self._require_page()
        if err:
            return err
        from arelis.browser.wait_for import (
            WAIT_POLL_S,
            clamp_wait_seconds,
            has_wait_needle,
            page_needles_hit,
            wait_output,
        )

        has = has_wait_needle(url=url, text=text, heading=heading)
        delay = clamp_wait_seconds(seconds, has_needle=has)
        if not has:
            await cooperative_wait(delay)
            landed = str(self._page.url or "") if self._page is not None else ""
            output, data = wait_output(
                hit=True, seconds=delay, landed_url=landed
            )
            return ActionResult(ok=True, output=output, data=data)
        deadline = _monotonic() + delay
        signals: dict[str, str] = {}
        hit = False
        while True:
            signals = await self._page_needles()
            hit = page_needles_hit(
                landed_url=signals.get("url") or "",
                title=signals.get("title") or "",
                heading=signals.get("heading") or "",
                page_text=signals.get("text") or "",
                want_url=url,
                want_text=text,
                want_heading=heading,
            )
            if hit:
                break
            remaining = deadline - _monotonic()
            if remaining <= 0:
                break
            await cooperative_wait(min(WAIT_POLL_S, remaining))
        output, data = wait_output(
            hit=hit,
            seconds=delay,
            landed_url=signals.get("url") or "",
            want_url=url,
            want_text=text,
            want_heading=heading,
        )
        data["title"] = signals.get("title") or ""
        return ActionResult(ok=True, output=output, data=data)

    async def watch(
        self,
        *,
        url: str = "",
        text: str = "",
        heading: str = "",
    ) -> ActionResult:
        err = await self._require_page()
        if err:
            return err
        from arelis.browser.wait_for import has_wait_needle, page_needles_hit

        if not has_wait_needle(url=url, text=text, heading=heading):
            return ActionResult(
                ok=False,
                output="watch needs url, text, or heading to poll for.",
            )
        if getattr(self, "watch_stop", False):
            return ActionResult(
                ok=True,
                output="Watch cancelled.",
                data={
                    "hit": False,
                    "cancelled": True,
                    "url": str(self._page.url or "") if self._page is not None else "",
                },
            )
        signals = await self._page_needles()
        hit = page_needles_hit(
            landed_url=signals.get("url") or "",
            title=signals.get("title") or "",
            heading=signals.get("heading") or "",
            page_text=signals.get("text") or "",
            want_url=url,
            want_text=text,
            want_heading=heading,
        )
        landed = signals.get("url") or ""
        if hit:
            return ActionResult(
                ok=True,
                output=f"Watch hit, {landed}",
                data={
                    "hit": True,
                    "watch_hit": True,
                    "url": landed,
                    "title": signals.get("title") or "",
                },
            )
        return ActionResult(
            ok=True,
            output=f"Watch still waiting, {landed}",
            data={
                "hit": False,
                "url": landed,
                "title": signals.get("title") or "",
            },
        )

    async def _page_needles(self) -> dict[str, str]:
        if self._page is None:
            return {}
        try:
            raw = await self._page.evaluate(PAGE_NEEDLES_JS)
        except Exception:
            return {"url": str(self._page.url or "")}
        if not isinstance(raw, dict):
            return {"url": str(self._page.url or "")}
        return {
            "url": str(raw.get("url") or self._page.url or ""),
            "title": str(raw.get("title") or ""),
            "heading": str(raw.get("heading") or ""),
            "text": str(raw.get("text") or ""),
        }

    async def _poll_leave_login(self, requested: str) -> None:
        """SPA bounce after a login URL still paints as /login for a beat."""
        from arelis.browser.wait_for import NAV_LOGIN_POLL_S, WAIT_POLL_S
        from arelis.browser.walls import is_login_url

        if self._page is None or not is_login_url(requested):
            return
        if not is_login_url(str(self._page.url or "")):
            return
        deadline = _monotonic() + NAV_LOGIN_POLL_S
        while is_login_url(str(self._page.url or "")):
            remaining = deadline - _monotonic()
            if remaining <= 0:
                return
            await cooperative_wait(min(WAIT_POLL_S, remaining))

    async def settle(self, *, timeout_s: float = SETTLE_S) -> ActionResult:
        """Wait until a result-like link exists, or the cap. Not networkidle."""
        err = await self._require_page()
        if err:
            return err
        assert self._page is not None
        cap = max(0.4, min(float(timeout_s), 8.0))
        deadline = _monotonic() + cap
        try:
            while True:
                try:
                    hit = await self._page.evaluate(SETTLE_HAS_RESULT_JS)
                except Exception:
                    hit = False
                if hit:
                    return ActionResult(
                        ok=True, output="Settled.", data={"settled": True}
                    )
                remaining = deadline - _monotonic()
                if remaining <= 0:
                    return ActionResult(
                        ok=True,
                        output="Settled (timeout).",
                        data={"settled": False},
                    )
                await cooperative_wait(min(SETTLE_POLL_S, remaining))
        except Exception as exc:
            self._page = None
            return _playwright_fail(exc)

    async def back(self) -> ActionResult:
        err = await self._require_page()
        if err:
            return err
        assert self._page is not None
        try:
            await self._page.go_back(wait_until="domcontentloaded")
            title = await self._page.title()
            return ActionResult(
                ok=True,
                output=f"Went back to {self._page.url}",
                data={"url": self._page.url, "title": title},
            )
        except Exception as exc:
            self._page = None
            return _playwright_fail(exc)

    async def forward(self) -> ActionResult:
        err = await self._require_page()
        if err:
            return err
        assert self._page is not None
        try:
            await self._page.go_forward(wait_until="domcontentloaded")
            title = await self._page.title()
            return ActionResult(
                ok=True,
                output=f"Went forward to {self._page.url}",
                data={"url": self._page.url, "title": title},
            )
        except Exception as exc:
            self._page = None
            return _playwright_fail(exc)

    async def reload(self) -> ActionResult:
        err = await self._require_page()
        if err:
            return err
        assert self._page is not None
        try:
            await self._page.reload(wait_until="domcontentloaded")
            title = await self._page.title()
            return ActionResult(
                ok=True,
                output=f"Reloaded {self._page.url}",
                data={"url": self._page.url, "title": title},
            )
        except Exception as exc:
            self._page = None
            return _playwright_fail(exc)
