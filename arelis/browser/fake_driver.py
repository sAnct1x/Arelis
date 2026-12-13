"""In-memory fake browser driver for offline tests and scenarios."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from arelis.browser.driver_types import (
    ActionResult,
    ElementInfo,
    _write_bytes_sync,
    format_tab_read,
    normalize_press_key,
)

# Minimal valid 1x1 PNG for FakeDriver (no Pillow dependency).
_FAKE_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00"
    b"\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
)


class FakeDriver:
    """In-memory driver for unit tests and foundation scenarios."""

    def __init__(self) -> None:
        self.browser = "chrome"
        self.private = False
        self.url = "about:blank"
        self.title = "New Tab"
        self.connected = False
        self.mode = "fake"
        self.relaunch_count = 0
        self.typed: list[tuple[str, str]] = []
        self.clicked: list[str] = []
        self._elements: dict[str, ElementInfo] = {
            "e1": ElementInfo(
                ref="e1",
                tag="a",
                role="link",
                text="Home",
                href="https://www.youtube.com/",
                region="header",
            ),
            "e2": ElementInfo(
                ref="e2",
                tag="input",
                role="textbox",
                type="search",
                text="Search",
                name="search_query",
            ),
            "e6": ElementInfo(
                ref="e6",
                tag="a",
                role="link",
                text="Never Gonna Give You Up",
                href="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                region="main",
            ),
            "e3": ElementInfo(
                ref="e3",
                tag="input",
                type="password",
                name="password",
                autocomplete="current-password",
            ),
            "e4": ElementInfo(
                ref="e4",
                tag="select",
                role="combobox",
                name="party_size",
                text="2",
            ),
            "e5": ElementInfo(
                ref="e5",
                tag="button",
                role="button",
                text="Pay",
            ),
            "e11": ElementInfo(
                ref="e11",
                tag="button",
                role="button",
                text="Sign in",
            ),
            "e24": ElementInfo(
                ref="e24",
                tag="button",
                role="button",
                text="Sign in to like videos, comment, and subscribe",
            ),
            "e7": ElementInfo(
                ref="e7",
                tag="input",
                role="textbox",
                type="email",
                name="email",
                text="Email",
            ),
            "e8": ElementInfo(
                ref="e8",
                tag="input",
                role="textbox",
                type="tel",
                name="phone",
                text="Phone",
            ),
            "e9": ElementInfo(
                ref="e9",
                tag="input",
                role="textbox",
                type="text",
                name="name",
                text="Name",
            ),
            "e10": ElementInfo(
                ref="e10",
                tag="input",
                type="file",
                name="file",
                text="Choose file",
            ),
            "e12": ElementInfo(
                ref="e12",
                tag="a",
                role="link",
                text="Download report",
                href="https://example.com/report.csv",
            ),
        }
        # Optional extra signals for tests: {"recaptcha": True} etc.
        self.simulate_wall: dict[str, Any] = {}
        self.scrolled: list[str] = []
        self.pressed: list[str] = []
        self.selected: list[tuple[str, str]] = []
        self.waited: list[float] = []
        self.settled: list[float] = []
        self.glowed: list[str] = []
        self.hovered: list[str] = []
        self.dblclicked: list[str] = []
        self.right_clicked: list[str] = []
        self.dragged: list[tuple[str, str]] = []
        self.downloaded: list[str] = []
        self.uploaded: list[tuple[str, str]] = []
        self._tabs: list[dict[str, str]] = [
            {"index": "0", "title": "New Tab", "url": "about:blank"},
        ]
        self._history: list[tuple[str, str]] = []
        self._future: list[tuple[str, str]] = []
        self._active = 0
        # When True, ensure() reports PROFILE_LOCKED unless relaunch=True.
        self.simulate_locked = False
        # When True, page actions fail with CDP_DEAD until relaunch=True.
        self.fail_until_relaunch = False
        self.heading = ""
        self.page_text = "Home\nSearch\nArelis test page. Welcome to the fake tab."
        # Test hook: requested URL → landed URL (login bounce, etc.).
        self.redirects: dict[str, str] = {}
        # Test hook: first wait-for applies this URL (SPA bounce after paint).
        self.pending_wait_url: str = ""
        # Test hook: operator grabbed the page between steps.
        self.user_took_over = False
        self.watch_stop = False

    async def ensure(
        self,
        browser: str,
        *,
        private: bool = False,
        relaunch: bool = False,
    ) -> ActionResult:
        if self.simulate_locked and not relaunch and not self.connected:
            label = str(browser).capitalize()
            return ActionResult(
                ok=False,
                output=(
                    f"{label} profile in use, already open without debugging. "
                    "open/navigate will restart with control after Allow, then "
                    f"open the URL. Or close {label} / Allow relaunch. "
                    "Do not screenshot until connected."
                ),
                data={"code": "PROFILE_LOCKED", "browser": browser},
            )
        if relaunch:
            self.relaunch_count += 1
            self.simulate_locked = False
        self.browser = browser
        self.private = private
        self.connected = True
        self.mode = "relaunch" if relaunch else "attach"
        return ActionResult(
            ok=True,
            output=f"Connected to {browser} ({self.mode}"
            + (", private" if private else "")
            + ").",
            data={"browser": browser, "mode": self.mode, "private": private},
        )

    async def open_url_os(self, url: str, browser: str = "chrome") -> ActionResult:
        """Plain open for tests, no lock / relaunch path."""
        self.browser = browser
        self.connected = True
        self.mode = "os_open"
        self.url = url
        self.title = url
        self._tabs[self._active] = {
            "index": str(self._active),
            "title": self.title,
            "url": url,
        }
        return ActionResult(
            ok=True,
            output=f"Opened {url} in {browser}.",
            data={"mode": "os_open", "browser": browser, "url": url},
        )

    def _push_history(self) -> None:
        current = (self.url, self.title)
        if current[0] and (not self._history or self._history[-1] != current):
            self._history.append(current)
        self._future.clear()

    def _dead_until_relaunch(self) -> ActionResult | None:
        if self.fail_until_relaunch and self.relaunch_count < 1:
            return ActionResult(
                ok=False,
                output=(
                    "[fail:browser] Browser control failed (disconnected). "
                    "Call browser(action=relaunch, url=…) after Allow."
                ),
                data={"code": "CDP_DEAD"},
            )
        return None

    async def open_url(self, url: str) -> ActionResult:
        dead = self._dead_until_relaunch()
        if dead:
            return dead
        if not self.connected:
            return ActionResult(ok=False, output="Browser not connected.")
        from arelis.browser.walls import nav_landed_note

        self._push_history()
        landed = self.redirects.get(url) or self.redirects.get(url.rstrip("/")) or url
        self.url = landed
        self.title = landed
        self.heading = ""
        self.page_text = f"Opened page at {landed}."
        self._tabs[self._active] = {
            "index": str(self._active),
            "title": self.title,
            "url": landed,
        }
        output = f"Opened {landed}"
        note = nav_landed_note(url, landed)
        if note:
            output = f"{output}\n\n{note}"
        return ActionResult(
            ok=True,
            output=output,
            data={"url": landed, "title": self.title, "requested_url": url},
        )

    async def navigate(self, url: str) -> ActionResult:
        return await self.open_url(url)

    async def snapshot(self, *, max_chars: int = 6000, focus: str = "") -> ActionResult:
        dead = self._dead_until_relaunch()
        if dead:
            return dead
        if not self.connected:
            return ActionResult(ok=False, output="Browser not connected.")
        from arelis.browser.hold import set_drive_labels
        from arelis.browser.snapshot import format_result_lines

        set_drive_labels(
            {ref: info.text or info.name for ref, info in self._elements.items()}
        )
        if (focus or "").strip().lower() == "results":
            results = format_result_lines(self._elements)
            text = "\n".join(
                [f"title: {self.title}", f"url: {self.url}", results or "results:"]
            )
        else:
            lines = [f"title: {self.title}", f"url: {self.url}", "elements:"]
            for info in self._elements.values():
                lines.append(info.line())
            text = "\n".join(lines)
        if len(text) > max_chars:
            text = text[: max_chars - 20] + "\n…(snapshot truncated)"
        return ActionResult(
            ok=True,
            output=text,
            data={
                "url": self.url,
                "title": self.title,
                "refs": list(self._elements),
                "focus": (focus or "").strip().lower(),
            },
        )

    async def read(self, *, max_chars: int = 3500) -> ActionResult:
        if not self.connected:
            return ActionResult(ok=False, output="Browser not connected.")
        text = format_tab_read(
            title=self.title,
            url=self.url,
            heading=self.heading,
            body=self.page_text,
            max_chars=max_chars,
        )
        return ActionResult(
            ok=True,
            output=text,
            data={
                "url": self.url,
                "title": self.title,
                "heading": self.heading,
                "chars": len(text),
                "untrusted": True,
            },
        )

    async def probe_wall_signals(self) -> dict[str, Any]:
        extra = dict(self.simulate_wall or {})
        extra.setdefault("url", self.url)
        extra.setdefault("title", self.title)
        extra.setdefault(
            "password",
            any(info.is_secret_field() for info in self._elements.values()),
        )
        extra.setdefault(
            "card",
            any(
                "cc-" in (info.autocomplete or "").lower()
                or "card" in (info.name or "").lower()
                for info in self._elements.values()
            ),
        )
        return extra

    async def click(self, ref: str) -> ActionResult:
        dead = self._dead_until_relaunch()
        if dead:
            return dead
        info = self._elements.get(ref)
        if info is None:
            return ActionResult(ok=False, output=f"Unknown ref {ref!r}. Call snapshot.")
        from arelis.browser.walls import attach_wall, detect_wall

        wall = detect_wall(click_label=info.text or info.name)
        if wall is not None and wall.kind == "pay":
            return attach_wall(
                ActionResult(
                    ok=False,
                    output=f"Stopped before [{ref}] {info.text or info.tag}.",
                    data={"ref": ref, "label": info.text, "url": self.url},
                ),
                wall,
                ok=False,
            )
        self.glowed.append(ref)
        self.clicked.append(ref)
        if info.href:
            self._push_history()
            self.url = info.href
            self.title = info.text or info.href
        return ActionResult(
            ok=True,
            output=f"Clicked [{ref}] {info.text or info.tag}",
            data={"ref": ref, "url": self.url, "label": info.text},
        )

    def _pointer_target(
        self, ref: str, *, x: float | None = None, y: float | None = None
    ) -> tuple[str, ActionResult | None]:
        if x is not None and y is not None:
            key = f"xy:{int(x)},{int(y)}"
            return key, None
        info = self._elements.get(ref)
        if info is None:
            return "", ActionResult(
                ok=False, output=f"Unknown ref {ref!r}. Call snapshot."
            )
        return ref, None

    async def hover(
        self,
        ref: str = "",
        *,
        x: float | None = None,
        y: float | None = None,
    ) -> ActionResult:
        if not self.connected:
            return ActionResult(ok=False, output="Browser not connected.")
        key, err = self._pointer_target(ref, x=x, y=y)
        if err:
            return err
        self.glowed.append(key)
        self.hovered.append(key)
        return ActionResult(
            ok=True,
            output=f"Hovered [{key}]",
            data={"ref": ref, "x": x, "y": y, "glowed": True, "url": self.url},
        )

    async def dblclick(
        self,
        ref: str = "",
        *,
        x: float | None = None,
        y: float | None = None,
    ) -> ActionResult:
        if not self.connected:
            return ActionResult(ok=False, output="Browser not connected.")
        key, err = self._pointer_target(ref, x=x, y=y)
        if err:
            return err
        info = self._elements.get(ref)
        if info is not None:
            from arelis.browser.walls import attach_wall, detect_wall

            wall = detect_wall(click_label=info.text or info.name)
            if wall is not None and wall.kind == "pay":
                return attach_wall(
                    ActionResult(
                        ok=False,
                        output=f"Stopped before [{ref}] {info.text or info.tag}.",
                        data={"ref": ref, "label": info.text, "url": self.url},
                    ),
                    wall,
                    ok=False,
                )
        self.glowed.append(key)
        self.dblclicked.append(key)
        return ActionResult(
            ok=True,
            output=f"Double-clicked [{key}]",
            data={"ref": ref, "x": x, "y": y, "glowed": True, "url": self.url},
        )

    async def right_click(
        self,
        ref: str = "",
        *,
        x: float | None = None,
        y: float | None = None,
    ) -> ActionResult:
        if not self.connected:
            return ActionResult(ok=False, output="Browser not connected.")
        key, err = self._pointer_target(ref, x=x, y=y)
        if err:
            return err
        self.glowed.append(key)
        self.right_clicked.append(key)
        return ActionResult(
            ok=True,
            output=f"Right-clicked [{key}]",
            data={"ref": ref, "x": x, "y": y, "glowed": True, "url": self.url},
        )

    async def drag(
        self,
        ref: str = "",
        *,
        to: str = "",
        x: float | None = None,
        y: float | None = None,
        to_x: float | None = None,
        to_y: float | None = None,
    ) -> ActionResult:
        if not self.connected:
            return ActionResult(ok=False, output="Browser not connected.")
        src, err = self._pointer_target(ref, x=x, y=y)
        if err:
            return err
        dest, dest_err = self._pointer_target(to, x=to_x, y=to_y)
        if dest_err:
            return dest_err
        self.glowed.append(src)
        self.dragged.append((src, dest))
        return ActionResult(
            ok=True,
            output=f"Dragged [{src}] to [{dest}]",
            data={
                "ref": ref,
                "to": to,
                "x": x,
                "y": y,
                "to_x": to_x,
                "to_y": to_y,
                "glowed": True,
                "url": self.url,
            },
        )

    async def type_text(self, ref: str, text: str) -> ActionResult:
        info = self._elements.get(ref)
        if info is None:
            return ActionResult(ok=False, output=f"Unknown ref {ref!r}. Call snapshot.")
        if info.is_file_field():
            return ActionResult(
                ok=False,
                output="type=file is refused. Use browser(action=upload, path=…).",
                data={"code": "FILE_INPUT", "ref": ref},
            )
        if info.is_secret_field():
            return ActionResult(
                ok=False,
                output=(
                    "Refused to type into a password/OTP field. "
                    "Arelis does not enter credentials, sign in yourself."
                ),
                data={"code": "SECRET_FIELD", "ref": ref},
            )
        self.typed.append((ref, text))
        info.text = text
        return ActionResult(
            ok=True,
            output=f"Typed into [{ref}]",
            data={"ref": ref, "length": len(text)},
        )

    def _sync_active_tab(self) -> None:
        self._tabs[self._active] = {
            "index": str(self._active),
            "title": self.title,
            "url": self.url,
        }

    async def tabs(
        self,
        *,
        select: int | str | None = None,
        op: str = "",
        url: str = "",
    ) -> ActionResult:
        from arelis.browser.places import format_tab_list, parse_tab_select, pick_tab

        kind = (op or "").strip().lower()
        idx, title_needle = parse_tab_select(select)
        if kind == "close" and title_needle:
            return ActionResult(
                ok=False,
                output=(
                    "Close is the current tab only. "
                    "Select the tab first, then tabs with tab=close. "
                    "No close-by-title."
                ),
                data={"code": "CLOSE_BY_TITLE"},
            )
        if kind == "new":
            self._sync_active_tab()
            self._active = len(self._tabs)
            target = (url or "").strip() or "about:blank"
            self.url = target
            self.title = target
            self._tabs.append(
                {"index": str(self._active), "title": self.title, "url": self.url}
            )
            self._history.clear()
            self._future.clear()
            return ActionResult(
                ok=True,
                output=f"Opened tab {self._active}: {self.url}",
                data={"tabs": list(self._tabs), "active": self._active, "url": self.url},
            )
        if kind == "close":
            if len(self._tabs) <= 1:
                self.url = "about:blank"
                self.title = "New Tab"
                self._tabs = [{"index": "0", "title": self.title, "url": self.url}]
                self._active = 0
                self._history.clear()
                self._future.clear()
                return ActionResult(
                    ok=True,
                    output="Closed the last tab, blank tab stays.",
                    data={"tabs": list(self._tabs), "active": 0},
                )
            self._tabs.pop(self._active)
            self._active = min(self._active, len(self._tabs) - 1)
            for i, tab in enumerate(self._tabs):
                tab["index"] = str(i)
            tab = self._tabs[self._active]
            self.url = tab["url"]
            self.title = tab["title"]
            return ActionResult(
                ok=True,
                output=f"Closed a tab. Now {self._active}: {self.title}",
                data={"tabs": list(self._tabs), "active": self._active},
            )
        if idx is not None or title_needle:
            chosen, err = pick_tab(self._tabs, index=idx, title=title_needle)
            if err or chosen is None:
                return ActionResult(ok=False, output=err or "No tab.")
            self._sync_active_tab()
            self._active = chosen
            tab = self._tabs[chosen]
            self.url = tab["url"]
            self.title = tab["title"]
            return ActionResult(
                ok=True,
                output=f"Selected tab {chosen}: {tab['title']}",
                data={
                    "tabs": list(self._tabs),
                    "active": chosen,
                    "url": self.url,
                    "title": self.title,
                },
            )
        return ActionResult(
            ok=True,
            output=format_tab_list(self._tabs, active=self._active),
            data={"tabs": list(self._tabs), "active": self._active},
        )

    async def screenshot(
        self, path: str, *, full_page: bool = False
    ) -> ActionResult:
        if not self.connected:
            return ActionResult(ok=False, output="Browser not connected.")
        abs_path = await asyncio.to_thread(_write_bytes_sync, path, _FAKE_PNG)
        return ActionResult(
            ok=True,
            output=f"Screenshot saved ({'full page' if full_page else 'viewport'}).",
            data={
                "path": abs_path,
                "url": self.url,
                "title": self.title,
                "full_page": bool(full_page),
                "bytes": len(_FAKE_PNG),
            },
        )

    async def scroll(
        self,
        *,
        direction: str = "down",
        amount: int = 600,
        ref: str = "",
    ) -> ActionResult:
        if not self.connected:
            return ActionResult(ok=False, output="Browser not connected.")
        if ref:
            if ref not in self._elements:
                return ActionResult(ok=False, output=f"Unknown ref {ref!r}.")
            self.scrolled.append(f"ref:{ref}")
            return ActionResult(ok=True, output=f"Scrolled [{ref}] into view.")
        way = (direction or "down").strip().lower() or "down"
        self.scrolled.append(f"{way}:{amount}")
        return ActionResult(ok=True, output=f"Scrolled {way} {amount}px.")

    async def press(self, key: str) -> ActionResult:
        if not self.connected:
            return ActionResult(ok=False, output="Browser not connected.")
        mapped = normalize_press_key(key)
        if not mapped:
            return ActionResult(ok=False, output=f"Unsupported key {key!r}.")
        self.pressed.append(mapped)
        return ActionResult(ok=True, output=f"Pressed {mapped}.")

    async def select_option(self, ref: str, value: str) -> ActionResult:
        if not self.connected:
            return ActionResult(ok=False, output="Browser not connected.")
        info = self._elements.get(ref)
        if info is None:
            return ActionResult(ok=False, output=f"Unknown ref {ref!r}.")
        from arelis.browser.snapshot import is_select

        if not is_select(info):
            return ActionResult(ok=False, output=f"[{ref}] is not a dropdown.")
        info.text = value
        self.selected.append((ref, value))
        return ActionResult(ok=True, output=f"Selected {value!r} on [{ref}].")

    async def wait(
        self,
        seconds: float = 1.0,
        *,
        url: str = "",
        text: str = "",
        heading: str = "",
    ) -> ActionResult:
        if not self.connected:
            return ActionResult(ok=False, output="Browser not connected.")
        from arelis.browser.wait_for import (
            clamp_wait_seconds,
            has_wait_needle,
            page_needles_hit,
            wait_output,
        )

        has = has_wait_needle(url=url, text=text, heading=heading)
        delay = clamp_wait_seconds(seconds, has_needle=has)
        self.waited.append(delay)
        if has and self.pending_wait_url:
            landed = self.pending_wait_url
            self.pending_wait_url = ""
            self.url = landed
            self.title = landed
            self.page_text = f"Opened page at {landed}."
            self._tabs[self._active] = {
                "index": str(self._active),
                "title": self.title,
                "url": landed,
            }
        hit = page_needles_hit(
            landed_url=self.url,
            title=self.title,
            heading=self.heading,
            page_text=self.page_text,
            want_url=url,
            want_text=text,
            want_heading=heading,
        )
        output, data = wait_output(
            hit=hit if has else True,
            seconds=delay,
            landed_url=self.url,
            want_url=url,
            want_text=text,
            want_heading=heading,
        )
        data["title"] = self.title
        return ActionResult(ok=True, output=output, data=data)

    async def watch(
        self,
        *,
        url: str = "",
        text: str = "",
        heading: str = "",
    ) -> ActionResult:
        if not self.connected:
            return ActionResult(ok=False, output="Browser not connected.")
        from arelis.browser.wait_for import has_wait_needle, page_needles_hit

        if not has_wait_needle(url=url, text=text, heading=heading):
            return ActionResult(
                ok=False,
                output="watch needs url, text, or heading to poll for.",
            )
        if self.watch_stop:
            return ActionResult(
                ok=True,
                output="Watch cancelled.",
                data={"hit": False, "cancelled": True, "url": self.url},
            )
        if self.pending_wait_url:
            landed = self.pending_wait_url
            self.pending_wait_url = ""
            self.url = landed
            self.title = landed
            self.page_text = f"Opened page at {landed}."
        hit = page_needles_hit(
            landed_url=self.url,
            title=self.title,
            heading=self.heading,
            page_text=self.page_text,
            want_url=url,
            want_text=text,
            want_heading=heading,
        )
        if hit:
            return ActionResult(
                ok=True,
                output=f"Watch hit, {self.url}",
                data={
                    "hit": True,
                    "watch_hit": True,
                    "url": self.url,
                    "title": self.title,
                },
            )
        return ActionResult(
            ok=True,
            output=f"Watch still waiting, {self.url}",
            data={"hit": False, "url": self.url, "title": self.title},
        )

    async def download(self, path: str, *, ref: str = "") -> ActionResult:
        if not self.connected:
            return ActionResult(ok=False, output="Browser not connected.")
        if ref and ref not in self._elements:
            return ActionResult(ok=False, output=f"Unknown ref {ref!r}. Call snapshot.")
        if ref:
            self.glowed.append(ref)
            self.clicked.append(ref)
        from arelis.browser.files import file_ready_payload

        body = f"fake download from {self.url}\n".encode()
        abs_path = await asyncio.to_thread(_write_bytes_sync, path, body)
        self.downloaded.append(abs_path)
        data = file_ready_payload(Path(abs_path), kind="download")
        data["ref"] = ref
        data["url"] = self.url
        return ActionResult(
            ok=True,
            output=f"Downloaded {Path(abs_path).name}",
            data=data,
        )

    async def upload(self, ref: str, path: str) -> ActionResult:
        if not self.connected:
            return ActionResult(ok=False, output="Browser not connected.")
        info = self._elements.get(ref)
        if info is None:
            return ActionResult(ok=False, output=f"Unknown ref {ref!r}. Call snapshot.")
        if not info.is_file_field():
            return ActionResult(
                ok=False,
                output=f"[{ref}] is not a file input. Snapshot and upload to type=file.",
                data={"code": "NOT_FILE", "ref": ref},
            )
        self.glowed.append(ref)
        self.uploaded.append((ref, path))
        info.text = Path(path).name
        return ActionResult(
            ok=True,
            output=f"Uploaded {Path(path).name} to [{ref}]",
            data={"ref": ref, "path": path, "name": Path(path).name},
        )

    async def pdf(self, path: str) -> ActionResult:
        if not self.connected:
            return ActionResult(ok=False, output="Browser not connected.")
        from arelis.browser.files import fake_pdf_bytes, file_ready_payload

        abs_path = await asyncio.to_thread(_write_bytes_sync, path, fake_pdf_bytes())
        data = file_ready_payload(Path(abs_path), kind="pdf", title=self.title)
        data["url"] = self.url
        return ActionResult(
            ok=True,
            output=f"Saved tab PDF {Path(abs_path).name}",
            data=data,
        )

    async def back(self) -> ActionResult:
        if not self.connected:
            return ActionResult(ok=False, output="Browser not connected.")
        if not self._history:
            return ActionResult(ok=False, output="Nothing to go back to.")
        self._future.append((self.url, self.title))
        self.url, self.title = self._history.pop()
        self._tabs[self._active] = {
            "index": str(self._active),
            "title": self.title,
            "url": self.url,
        }
        return ActionResult(
            ok=True,
            output=f"Went back to {self.url}",
            data={"url": self.url, "title": self.title},
        )

    async def forward(self) -> ActionResult:
        if not self.connected:
            return ActionResult(ok=False, output="Browser not connected.")
        if not self._future:
            return ActionResult(ok=False, output="Nothing to go forward to.")
        self._history.append((self.url, self.title))
        self.url, self.title = self._future.pop()
        self._tabs[self._active] = {
            "index": str(self._active),
            "title": self.title,
            "url": self.url,
        }
        return ActionResult(
            ok=True,
            output=f"Went forward to {self.url}",
            data={"url": self.url, "title": self.title},
        )

    async def reload(self) -> ActionResult:
        if not self.connected:
            return ActionResult(ok=False, output="Browser not connected.")
        return ActionResult(
            ok=True,
            output=f"Reloaded {self.url}",
            data={"url": self.url, "title": self.title},
        )

    async def settle(self, *, timeout_s: float = 4.0) -> ActionResult:
        if not self.connected:
            return ActionResult(ok=False, output="Browser not connected.")
        self.settled.append(float(timeout_s))
        return ActionResult(ok=True, output="Settled.", data={"settled": True})

    async def close(self) -> None:
        self.connected = False
