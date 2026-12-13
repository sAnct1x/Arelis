"""Playwright DOM interactions, pointer/keyboard actions, tabs, and files."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

from arelis.browser.driver_types import (
    CLICK_TIMEOUT_MS,
    ActionResult,
    ElementInfo,
    _ensure_parent_dir,
    _file_size_sync,
    _is_cdp_dead,
    _playwright_fail,
    normalize_press_key,
)
from arelis.browser.hold import cooperative_wait
from arelis.browser.playwright_js import SCROLL_FALLBACK_JS, _glow_ref, _glow_xy
from arelis.browser.playwright_nav import _PlaywrightNavigation


class PlaywrightDriver(_PlaywrightNavigation):
    """Drive a real browser via Playwright CDP or Firefox launch."""

    async def _resolve_locator(self, ref: str) -> Any:
        """Return a Playwright locator for ``[data-arelis-ref="ref"]`` across same-origin frames."""
        assert self._page is not None
        selector = f'[data-arelis-ref="{ref}"]'
        main_loc = self._page.locator(selector)
        frames = list(getattr(self._page, "frames", ()) or ())
        if len(frames) <= 1:
            return main_loc
        try:
            if await main_loc.count() > 0:
                return main_loc
        except Exception:
            # Main frame may be mid-navigation; fall through to scan child frames.
            pass
        for frame in frames:
            if frame is getattr(self._page, "main_frame", None):
                continue
            try:
                floc = frame.locator(selector)
                if await floc.count() > 0:
                    return floc
            except Exception:
                # Cross-origin or detached iframe cannot be queried; skip to next frame.
                continue
        return main_loc

    async def _adopt_new_page_if_opened(self, before_pages: list[Any]) -> bool:
        """If a click/key opened a new tab or popup in our context, switch to it."""
        if self._context is None:
            return False
        try:
            after_pages = list(self._context.pages)
        except Exception:
            # Context detached or closed; no new page to adopt.
            return False
        new_pages = [p for p in after_pages if p not in before_pages]
        if not new_pages:
            return False
        chosen = new_pages[-1]
        try:
            url = str(chosen.url or "")
            if not url or url == "about:blank":
                await cooperative_wait(0.25)
        except Exception:
            # Popup URL property may not be ready yet; continue and adopt the page.
            pass
        self._page = chosen
        try:
            await chosen.bring_to_front()
        except Exception:
            # Test fakes or headless contexts may not support bring_to_front.
            pass
        return True

    async def _click_once(self, ref: str, info: ElementInfo) -> ActionResult:
        assert self._page is not None
        before = list(self._context.pages) if self._context is not None else []
        try:
            loc = await self._resolve_locator(ref)
            await loc.first.click(timeout=CLICK_TIMEOUT_MS)
            await self._adopt_new_page_if_opened(before)
            return ActionResult(
                ok=True,
                output=f"Clicked [{ref}] {info.text or info.tag}",
                data={
                    "ref": ref,
                    "url": self._page.url,
                    "label": info.text,
                },
            )
        except Exception as exc:
            return self._fail_keep_or_drop(exc)

    async def click(self, ref: str) -> ActionResult:
        err = await self._require_page()
        if err:
            return err
        assert self._page is not None
        if ref not in self._refs:
            return ActionResult(
                ok=False,
                output=f"Unknown ref {ref!r}. Call snapshot first.",
            )
        info = self._refs[ref]
        from arelis.browser.walls import attach_wall, detect_wall

        wall = detect_wall(click_label=info.text or info.name)
        if wall is not None and wall.kind == "pay":
            return attach_wall(
                ActionResult(
                    ok=False,
                    output=f"Stopped before [{ref}] {info.text or info.tag}.",
                    data={"ref": ref, "label": info.text, "url": self._page.url},
                ),
                wall,
                ok=False,
            )
        first = await self._click_once(ref, info)
        if first.ok or str((first.data or {}).get("code") or "") == "CDP_DEAD":
            return first
        # Stale stamp: the outline found a node the click could not use.
        # Restamp once and try the same words again, inside this call.
        label = (info.text or info.name or "").strip()
        snap = await self.snapshot(max_chars=800)
        if not snap.ok:
            return first
        retry_ref = ""
        if label:
            from arelis.browser.snapshot import resolve_target_ref

            hit, resolve_err, _matches = resolve_target_ref(
                self._refs, text=label, kind="click"
            )
            if hit and not resolve_err:
                retry_ref = hit
        if not retry_ref and ref in self._refs:
            retry_ref = ref
        if not retry_ref:
            return first
        second = await self._click_once(retry_ref, self._refs[retry_ref])
        return second if second.ok else first

    async def hover(
        self,
        ref: str = "",
        *,
        x: float | None = None,
        y: float | None = None,
    ) -> ActionResult:
        return await self._pointer("hover", ref=ref, x=x, y=y)

    async def dblclick(
        self,
        ref: str = "",
        *,
        x: float | None = None,
        y: float | None = None,
    ) -> ActionResult:
        return await self._pointer("dblclick", ref=ref, x=x, y=y)

    async def right_click(
        self,
        ref: str = "",
        *,
        x: float | None = None,
        y: float | None = None,
    ) -> ActionResult:
        return await self._pointer("right_click", ref=ref, x=x, y=y)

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
        return await self._pointer(
            "drag", ref=ref, x=x, y=y, to=to, to_x=to_x, to_y=to_y
        )

    async def _pointer(
        self,
        verb: str,
        *,
        ref: str = "",
        x: float | None = None,
        y: float | None = None,
        to: str = "",
        to_x: float | None = None,
        to_y: float | None = None,
    ) -> ActionResult:
        err = await self._require_page()
        if err:
            return err
        assert self._page is not None
        xy: tuple[float, float] | None = (
            (float(x), float(y)) if x is not None and y is not None else None
        )
        info = None
        if xy is None:
            if not ref or ref not in self._refs:
                return ActionResult(
                    ok=False,
                    output=f"Unknown ref {ref!r}. Call snapshot first.",
                )
            info = self._refs[ref]
            from arelis.browser.walls import attach_wall, detect_wall

            wall = detect_wall(click_label=info.text or info.name)
            if wall is not None and wall.kind == "pay" and verb != "hover":
                return attach_wall(
                    ActionResult(
                        ok=False,
                        output=f"Stopped before [{ref}] {info.text or info.tag}.",
                        data={"ref": ref, "label": info.text, "url": self._page.url},
                    ),
                    wall,
                    ok=False,
                )
        try:
            if xy is not None:
                px, py = xy
                await _glow_xy(self._page, px, py)
                if verb == "hover":
                    await self._page.mouse.move(px, py)
                elif verb == "dblclick":
                    await self._page.mouse.dblclick(px, py)
                elif verb == "right_click":
                    await self._page.mouse.click(px, py, button="right")
                elif verb == "drag":
                    if to_x is None or to_y is None:
                        return ActionResult(
                            ok=False,
                            output="drag with x,y needs to_x and to_y.",
                        )
                    await self._page.mouse.move(px, py)
                    await self._page.mouse.down()
                    await self._page.mouse.move(float(to_x), float(to_y))
                    await self._page.mouse.up()
            else:
                await _glow_ref(self._page, ref)
                loc = await self._resolve_locator(ref)
                if verb == "hover":
                    await loc.first.hover(timeout=CLICK_TIMEOUT_MS)
                elif verb == "dblclick":
                    await loc.first.dblclick(timeout=CLICK_TIMEOUT_MS)
                elif verb == "right_click":
                    await loc.first.click(timeout=CLICK_TIMEOUT_MS, button="right")
                elif verb == "drag":
                    dest = await self._resolve_locator(to)
                    await loc.first.drag_to(dest.first, timeout=CLICK_TIMEOUT_MS)
            label = (info.text if info is not None else "") or ref or "pixels"
            return ActionResult(
                ok=True,
                output=f"{verb} [{ref or 'xy'}] {label}".strip(),
                data={
                    "ref": ref,
                    "to": to,
                    "x": x,
                    "y": y,
                    "glowed": True,
                    "url": self._page.url,
                    "label": label,
                },
            )
        except Exception as exc:
            return self._fail_keep_or_drop(exc)

    async def type_text(self, ref: str, text: str) -> ActionResult:
        err = await self._require_page()
        if err:
            return err
        assert self._page is not None
        info = self._refs.get(ref)
        if info is None:
            return ActionResult(
                ok=False,
                output=f"Unknown ref {ref!r}. Call snapshot first.",
            )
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
        try:
            loc = await self._resolve_locator(ref)
            try:
                await loc.first.fill(text, timeout=CLICK_TIMEOUT_MS)
            except Exception as fill_exc:
                if _is_cdp_dead(fill_exc):
                    raise
                await loc.first.click(timeout=CLICK_TIMEOUT_MS)
                await self._page.keyboard.press("Control+a")
                await self._page.keyboard.insert_text(text)
            return ActionResult(
                ok=True,
                output=f"Typed into [{ref}]",
                data={"ref": ref, "length": len(text)},
            )
        except Exception as extra_exc:
            return self._fail_keep_or_drop(extra_exc)

    async def tabs(
        self,
        *,
        select: int | str | None = None,
        op: str = "",
        url: str = "",
    ) -> ActionResult:
        from arelis.browser.places import format_tab_list, parse_tab_select, pick_tab

        err = await self._require_page()
        if err:
            return err
        assert self._context is not None
        try:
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
                page = await self._context.new_page()
                self._page = page
                target = (url or "").strip()
                if target:
                    await page.goto(target, wait_until="domcontentloaded")
                await page.bring_to_front()
                title = await page.title()
                return ActionResult(
                    ok=True,
                    output=f"Opened tab: {page.url}",
                    data={"url": page.url, "title": title, "active": "new"},
                )
            if kind == "close":
                pages = list(self._context.pages)
                current = self._page
                if current is None:
                    return ActionResult(ok=False, output="No tab to close.")
                if len(pages) <= 1:
                    await current.goto("about:blank", wait_until="domcontentloaded")
                    return ActionResult(
                        ok=True,
                        output="Closed the last tab, blank tab stays.",
                        data={"url": current.url, "title": await current.title()},
                    )
                close_i = pages.index(current) if current in pages else 0
                await current.close()
                remain = list(self._context.pages)
                self._page = remain[min(close_i, len(remain) - 1)]
                await self._page.bring_to_front()
                title = await self._page.title()
                return ActionResult(
                    ok=True,
                    output=f"Closed a tab. Now: {title}",
                    data={"url": self._page.url, "title": title},
                )
            rows: list[dict[str, Any]] = []
            for i, page in enumerate(self._context.pages):
                try:
                    title = await page.title()
                    href = page.url
                except Exception:
                    title, href = "?", "?"
                rows.append(
                    {
                        "index": i,
                        "title": title,
                        "url": href,
                        "active": page == self._page,
                    }
                )
            if idx is not None or title_needle:
                chosen, pick_err = pick_tab(rows, index=idx, title=title_needle)
                if pick_err or chosen is None:
                    return ActionResult(ok=False, output=pick_err or "No tab.")
                pages = list(self._context.pages)
                self._page = pages[chosen]
                await self._page.bring_to_front()
                title = await self._page.title()
                return ActionResult(
                    ok=True,
                    output=f"Selected tab {chosen}: {title}",
                    data={
                        "active": chosen,
                        "url": self._page.url,
                        "title": title,
                    },
                )
            return ActionResult(
                ok=True,
                output=format_tab_list(rows),
                data={"tabs": rows},
            )
        except Exception as exc:
            self._page = None
            return _playwright_fail(exc)

    async def screenshot(
        self, path: str, *, full_page: bool = False
    ) -> ActionResult:
        err = await self._require_page()
        if err:
            return err
        assert self._page is not None
        await asyncio.to_thread(_ensure_parent_dir, path)
        try:
            await self._page.screenshot(path=path, full_page=bool(full_page))
        except Exception as exc:
            fail = _playwright_fail(exc)
            if fail.data.get("code") == "CDP_DEAD":
                self._page = None
                return fail
            return ActionResult(
                ok=False,
                output=f"Screenshot failed: {exc}",
                data={"code": "SCREENSHOT_FAILED"},
            )
        try:
            size = await asyncio.to_thread(_file_size_sync, path)
            title = await self._page.title()
            abs_path = await asyncio.to_thread(os.path.abspath, path)
            return ActionResult(
                ok=True,
                output=f"Screenshot saved ({'full page' if full_page else 'viewport'}).",
                data={
                    "path": abs_path,
                    "url": self._page.url,
                    "title": title,
                    "full_page": bool(full_page),
                    "bytes": size,
                },
            )
        except Exception as exc:
            self._page = None
            return _playwright_fail(exc)

    async def scroll(
        self,
        *,
        direction: str = "down",
        amount: int = 600,
        ref: str = "",
    ) -> ActionResult:
        err = await self._require_page()
        if err:
            return err
        assert self._page is not None
        try:
            if ref:
                if ref not in self._refs:
                    return ActionResult(
                        ok=False,
                        output=f"Unknown ref {ref!r}. Call snapshot first.",
                    )
                loc = await self._resolve_locator(ref)
                await loc.first.scroll_into_view_if_needed(timeout=CLICK_TIMEOUT_MS)
                return ActionResult(ok=True, output=f"Scrolled [{ref}] into view.")
            way = (direction or "down").strip().lower() or "down"
            px = max(40, min(int(amount), 4000))
            dx, dy = 0, px
            if way == "up":
                dy = -px
            elif way == "left":
                dx, dy = -px, 0
            elif way == "right":
                dx, dy = px, 0
            elif way == "page":
                dy = int(
                    await self._page.evaluate("() => window.innerHeight || 600") or 600
                )
            await self._page.evaluate(SCROLL_FALLBACK_JS, [dx, dy])
            if way == "page":
                return ActionResult(ok=True, output="Scrolled one page down.")
            return ActionResult(ok=True, output=f"Scrolled {way} {px}px.")
        except Exception as exc:
            self._page = None
            return _playwright_fail(exc)

    async def press(self, key: str) -> ActionResult:
        err = await self._require_page()
        if err:
            return err
        assert self._page is not None
        mapped = normalize_press_key(key)
        if not mapped:
            return ActionResult(
                ok=False,
                output=f"Unsupported key {key!r}. Use Enter, Escape, Tab, arrows.",
            )
        before = list(self._context.pages) if self._context is not None else []
        try:
            await self._page.keyboard.press(mapped)
            if mapped == "Enter":
                await self._adopt_new_page_if_opened(before)
            return ActionResult(ok=True, output=f"Pressed {mapped}.")
        except Exception as exc:
            self._page = None
            return _playwright_fail(exc)

    async def select_option(self, ref: str, value: str) -> ActionResult:
        err = await self._require_page()
        if err:
            return err
        assert self._page is not None
        info = self._refs.get(ref)
        if info is None:
            return ActionResult(
                ok=False,
                output=f"Unknown ref {ref!r}. Call snapshot first.",
            )
        from arelis.browser.snapshot import is_select

        if not is_select(info):
            return ActionResult(ok=False, output=f"[{ref}] is not a dropdown.")
        if info.tag == "select":
            try:
                loc = await self._resolve_locator(ref)
                await loc.first.select_option(label=value, timeout=CLICK_TIMEOUT_MS)
                return ActionResult(ok=True, output=f"Selected {value!r} on [{ref}].")
            except Exception:
                try:
                    loc = await self._resolve_locator(ref)
                    await loc.first.select_option(value=value, timeout=CLICK_TIMEOUT_MS)
                    return ActionResult(ok=True, output=f"Selected {value!r} on [{ref}].")
                except Exception as exc:
                    self._page = None
                    return _playwright_fail(exc)
        # Custom ARIA combobox / listbox: click to open, then pick the matching option.
        try:
            loc = await self._resolve_locator(ref)
            await loc.first.click(timeout=CLICK_TIMEOUT_MS)
            await cooperative_wait(0.15)
            opt = self._page.get_by_role("option", name=value)
            if await opt.count() > 0:
                await opt.first.click(timeout=CLICK_TIMEOUT_MS)
            else:
                await self._page.get_by_text(value, exact=False).first.click(
                    timeout=CLICK_TIMEOUT_MS
                )
            return ActionResult(ok=True, output=f"Selected {value!r} on [{ref}].")
        except Exception as exc:
            return self._fail_keep_or_drop(exc)

    async def download(self, path: str, *, ref: str = "") -> ActionResult:
        err = await self._require_page()
        if err:
            return err
        assert self._page is not None
        from arelis.browser.files import file_ready_payload

        await asyncio.to_thread(_ensure_parent_dir, path)
        try:
            if ref:
                info = self._refs.get(ref)
                if info is None:
                    return ActionResult(
                        ok=False,
                        output=f"Unknown ref {ref!r}. Call snapshot first.",
                    )
                await _glow_ref(self._page, ref)
                async with self._page.expect_download(timeout=15_000) as pending:
                    loc = await self._resolve_locator(ref)
                    await loc.first.click(timeout=CLICK_TIMEOUT_MS)
                item = await pending.value
            else:
                return ActionResult(
                    ok=False,
                    output="download needs ref (the link or button that saves a file).",
                )
            suggested = str(item.suggested_filename or Path(path).name)
            await item.save_as(path)
            abs_path = await asyncio.to_thread(os.path.abspath, path)
            data = file_ready_payload(Path(abs_path), kind="download", title=suggested)
            data["ref"] = ref
            data["url"] = str(self._page.url or "")
            return ActionResult(
                ok=True,
                output=f"Downloaded {Path(abs_path).name}",
                data=data,
            )
        except Exception as exc:
            return self._fail_keep_or_drop(exc)

    async def upload(self, ref: str, path: str) -> ActionResult:
        err = await self._require_page()
        if err:
            return err
        assert self._page is not None
        info = self._refs.get(ref)
        if info is None:
            return ActionResult(
                ok=False,
                output=f"Unknown ref {ref!r}. Call snapshot first.",
            )
        if info.is_file_field() is False and str(info.type or "").lower() != "file":
            return ActionResult(
                ok=False,
                output=f"[{ref}] is not a file input. Snapshot and upload to type=file.",
                data={"code": "NOT_FILE", "ref": ref},
            )
        try:
            await _glow_ref(self._page, ref)
            loc = await self._resolve_locator(ref)
            await loc.first.set_input_files(path, timeout=CLICK_TIMEOUT_MS)
            return ActionResult(
                ok=True,
                output=f"Uploaded {Path(path).name} to [{ref}]",
                data={"ref": ref, "path": path, "name": Path(path).name},
            )
        except Exception as exc:
            return self._fail_keep_or_drop(exc)

    async def pdf(self, path: str) -> ActionResult:
        err = await self._require_page()
        if err:
            return err
        assert self._page is not None
        from arelis.browser.files import file_ready_payload

        await asyncio.to_thread(_ensure_parent_dir, path)
        try:
            await self._page.pdf(path=path)
            abs_path = await asyncio.to_thread(os.path.abspath, path)
            title = ""
            try:
                title = await self._page.title()
            except Exception:
                title = ""
            data = file_ready_payload(Path(abs_path), kind="pdf", title=title)
            data["url"] = str(self._page.url or "")
            return ActionResult(
                ok=True,
                output=f"Saved tab PDF {Path(abs_path).name}",
                data=data,
            )
        except Exception as exc:
            return self._fail_keep_or_drop(exc)
