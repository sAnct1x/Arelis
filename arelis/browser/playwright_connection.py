"""Playwright browser lifecycle, CDP attachment, Firefox launch, and dialog guard."""

from __future__ import annotations

import asyncio
import logging
import sys
import time
from typing import Any

from arelis.browser.driver_types import (
    _CDP_CONNECT_BACKOFF_CAP_S,
    _CDP_CONNECT_BACKOFF_S,
    _CDP_CONNECT_BUDGET_S,
    CLICK_TIMEOUT_MS,
    NAV_TIMEOUT_MS,
    ActionResult,
    ElementInfo,
    _is_cdp_dead,
    _playwright_fail,
)

log = logging.getLogger(__name__)

_real_time = time


def _monotonic() -> float:
    """Honor monkeypatching of arelis.browser.actions.time in tests."""
    actions_mod = sys.modules.get("arelis.browser.actions")
    mod_time = getattr(actions_mod, "time", None) if actions_mod is not None else None
    if mod_time is not None and mod_time is not _real_time:
        return float(mod_time.monotonic())
    return float(time.monotonic())


class _PlaywrightConnection:
    """Browser connection, tab picking, window placement, and failure handling."""

    def __init__(
        self, *, cdp_url: str = "http://127.0.0.1:9222", fresh_profile: bool = False
    ) -> None:
        self.cdp_url = cdp_url.rstrip("/")
        # tools.browser.fresh_profile (default false): when true the first window
        # this process opens starts empty; later relaunches in the same run keep
        # that window's state.
        self.fresh_profile = bool(fresh_profile)
        self._window_opened = False
        self._pw: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._page: Any = None
        self._refs: dict[str, ElementInfo] = {}
        self._browser_name = "chrome"
        self._private = False
        self._mode = ""
        self._placed = False
        self._fresh_launch = False
        self._last_dialog = ""

    async def ensure(
        self,
        browser: str,
        *,
        private: bool = False,
        relaunch: bool = False,
    ) -> ActionResult:
        from arelis.browser import launch as launch_mod

        if not launch_mod.playwright_available():
            return ActionResult(
                ok=False,
                output=(
                    "Playwright is not installed. Run: "
                    'pip install -e ".[browser]" && playwright install chromium firefox'
                ),
                data={"code": "NO_PLAYWRIGHT"},
            )

        self._browser_name = browser
        self._private = private

        if browser == "firefox":
            return await self._ensure_firefox(private=private)

        live = (
            not relaunch
            and self._browser is not None
            and self._page is not None
            and launch_mod.cdp_is_up(self.cdp_url)
        )
        if live:
            return await self._attach_cdp(mode="attach")

        chosen = launch_mod.prefer_cdp_url(self.cdp_url)
        if chosen != self.cdp_url:
            log.info(
                "CDP %s is not Arelis Chrome; using %s",
                self.cdp_url,
                chosen,
            )
            self.cdp_url = chosen

        fresh = self.fresh_profile and not self._window_opened
        if (
            fresh
            and not relaunch
            and launch_mod.cdp_is_up(self.cdp_url)
            and launch_mod.cdp_port_is_arelis(self.cdp_url) is True
        ):
            # Her window from an earlier run is still open. Its tabs and cookies
            # are not this session's: replace it rather than attach to it.
            relaunch = True

        if relaunch:
            launch_mod.terminate_browser_processes(browser)  # type: ignore[arg-type]
            await self._close_pw()
            proc = launch_mod.launch_chromium_cdp(
                browser,  # type: ignore[arg-type]
                cdp_url=self.cdp_url,
                restore_session=not fresh,
                fresh_profile=fresh,
            )
            if proc is None:
                log.warning("could not find %s executable", browser)
                return ActionResult(
                    ok=False,
                    output="I couldn't find the browser on this computer.",
                    data={"code": "NO_EXECUTABLE"},
                )
            if not launch_mod.wait_for_cdp(self.cdp_url, timeout_s=20.0):
                log.warning(
                    "launched %s but CDP did not come up on %s",
                    browser,
                    self.cdp_url,
                )
                return ActionResult(
                    ok=False,
                    output="The browser didn't open properly. Try again in a moment.",
                    data={"code": "CDP_TIMEOUT"},
                )
            self._fresh_launch = True
            self._window_opened = True
            self._placed = False
            return await self._attach_cdp(mode="relaunch")

        if launch_mod.cdp_is_up(self.cdp_url):
            self._window_opened = True
            return await self._attach_cdp(mode="attach")

        # Try launch with user profile.
        if launch_mod.profile_appears_locked(browser):  # type: ignore[arg-type]
            return ActionResult(
                ok=False,
                output=(
                    "Arelis Chrome is open but not controllable "
                    f"(CDP down on {self.cdp_url}). Allow relaunch to restart "
                    "HER window only, daily Chrome is left alone. "
                    "Do not screenshot until connected."
                ),
                data={"code": "PROFILE_LOCKED", "browser": browser},
            )

        proc = launch_mod.launch_chromium_cdp(
            browser,  # type: ignore[arg-type]
            cdp_url=self.cdp_url,
            restore_session=not fresh,
            fresh_profile=fresh,
        )
        if proc is None:
            log.warning("could not find %s executable", browser)
            return ActionResult(
                ok=False,
                output="I couldn't find the browser on this computer.",
                data={"code": "NO_EXECUTABLE"},
            )
        if not launch_mod.wait_for_cdp(self.cdp_url, timeout_s=15.0):
            # Launch may have bounced off a locked profile without our heuristic.
            if launch_mod.profile_appears_locked(browser):  # type: ignore[arg-type]
                return ActionResult(
                    ok=False,
                    output=(
                        "Arelis Chrome is open but not controllable. "
                        "Allow relaunch to restart her window only. "
                        "Daily Chrome is left alone. Do not screenshot until connected."
                    ),
                    data={"code": "PROFILE_LOCKED", "browser": browser},
                )
            log.warning(
                "launched %s but CDP did not come up on %s",
                browser,
                self.cdp_url,
            )
            return ActionResult(
                ok=False,
                output="The browser didn't open properly. Try again in a moment.",
                data={"code": "CDP_TIMEOUT"},
            )
        self._fresh_launch = True
        self._window_opened = True
        self._placed = False
        return await self._attach_cdp(mode="launch")

    async def _ensure_firefox(self, *, private: bool) -> ActionResult:
        import tempfile

        from arelis.browser.launch import pin_browsers_path

        # Before the import below: this is the one path that needs a browser
        # Playwright downloaded itself, so it is the one that decides where those
        # land. Chrome and Edge are attached over CDP and need nothing downloaded.
        pin_browsers_path()

        from playwright.async_api import async_playwright

        await self._close_pw()
        self._pw = await async_playwright().start()
        # Ephemeral profile (and private flag) — never the user's Firefox logins.
        from arelis.paths import installed_mac_temp_dir

        parent = installed_mac_temp_dir()
        tmp = tempfile.mkdtemp(
            prefix="arelis-firefox-",
            dir=None if parent is None else str(parent),
        )
        self._context = await self._pw.firefox.launch_persistent_context(
            user_data_dir=tmp,
            headless=False,
        )
        pages = self._context.pages
        self._page = pages[0] if pages else await self._context.new_page()
        self._mode = "firefox_private" if private else "firefox"
        return ActionResult(
            ok=True,
            output=f"Launched Firefox ({self._mode}).",
            data={"browser": "firefox", "mode": self._mode, "private": private},
        )

    async def _attach_cdp(self, *, mode: str) -> ActionResult:
        from arelis.browser.launch import pin_browsers_path

        pin_browsers_path()

        from playwright.async_api import async_playwright

        already = self._browser is not None and self._context is not None
        if already:
            # Keep the tab open/navigate just selected. Re-picking after a
            # launch-mode connect used to snap back to the front tab (Gmail).
            if self._page is None:
                self._page = await self._pick_page()
            self._mode = mode
            await self._present_window()
            return ActionResult(
                ok=True,
                output=f"Connected to {self._browser_name} ({mode}).",
                data={
                    "browser": self._browser_name,
                    "mode": mode,
                    "private": self._private,
                },
            )

        await self._close_pw()
        self._pw = await async_playwright().start()
        # Chrome can answer on the debug port, then refuse the connect for a
        # few seconds while it starts. Retry with backoff before giving up.
        deadline = _monotonic() + _CDP_CONNECT_BUDGET_S
        delay = _CDP_CONNECT_BACKOFF_S
        browser: Any = None
        while browser is None:
            try:
                browser = await self._pw.chromium.connect_over_cdp(self.cdp_url)
            except Exception as exc:
                remaining = deadline - _monotonic()
                if remaining <= 0:
                    log.warning("browser did not accept a connection in time: %s", exc)
                    await self._close_pw()
                    return ActionResult(
                        ok=False,
                        output="The browser took too long to open. Try again in a moment.",
                        data={
                            "code": "CDP_TIMEOUT",
                            "reason": "connect_refused",
                            "mode": mode,
                        },
                    )
                log.info("connect_over_cdp failed; retrying: %s", exc)
                await asyncio.sleep(min(delay, remaining))
                delay = min(delay * 2, _CDP_CONNECT_BACKOFF_CAP_S)
        self._browser = browser
        contexts = self._browser.contexts
        self._context = contexts[0] if contexts else await self._browser.new_context()
        self._page = await self._pick_page()
        self._mode = mode
        await self._present_window()
        return ActionResult(
            ok=True,
            output=f"Connected to {self._browser_name} ({mode}).",
            data={
                "browser": self._browser_name,
                "mode": mode,
                "private": self._private,
                "cdp": self.cdp_url,
            },
        )

    async def _present_window(self) -> None:
        """Show her Chrome. Park only a window we just started.

        After that the operator owns size and place. Clicks are CDP, the
        window does not need focus. It does need to be in front of Arelis
        the first time it opens, not behind the glass.
        """
        from arelis.browser.launch import (
            raise_arelis_chrome,
            should_park_window,
            window_placement,
        )

        park = should_park_window(
            fresh_launch=self._fresh_launch, already_placed=self._placed
        )
        if park and self._page is not None:
            x, y, w, h = window_placement()
            try:
                cdp = await self._page.context.new_cdp_session(self._page)
                info = await cdp.send("Browser.getWindowForTarget")
                await cdp.send(
                    "Browser.setWindowBounds",
                    {
                        "windowId": info["windowId"],
                        "bounds": {
                            "left": x,
                            "top": y,
                            "width": w,
                            "height": h,
                            "windowState": "normal",
                        },
                    },
                )
            except Exception:
                log.debug("could not place Arelis Chrome window", exc_info=True)
            self._placed = True
            self._fresh_launch = False
        raise_arelis_chrome(restore=True)

    async def _pick_page(self, *, prefer_url: str = "") -> Any:
        """Pick a page under the attached context.

        Multi-window Chrome often leaves several tabs; preferring the last page
        alone attaches to a buried tab. Prefer a URL match when known, else the
        last non-blank / non-chrome:// page, else pages[-1].
        """
        assert self._context is not None
        pages = list(self._context.pages)
        if not pages:
            return await self._context.new_page()

        prefer = (prefer_url or "").strip().lower()
        prefer_host = ""
        if prefer.startswith("http"):
            try:
                from urllib.parse import urlparse

                prefer_host = (urlparse(prefer).netloc or "").lower()
            except Exception:
                prefer_host = ""

        best: Any = pages[-1]
        best_score = -1
        for page in pages:
            try:
                url = str(page.url or "")
            except Exception:
                url = ""
            lowered = url.lower()
            score = 0
            if url and not lowered.startswith(("chrome://", "edge://", "about:blank")):
                score += 2
            if prefer and prefer in lowered:
                score += 10
            if prefer_host and prefer_host in lowered:
                score += 5
            # Stable tie-break: later tabs win when scores equal.
            if score >= best_score:
                best_score = score
                best = page
        return best

    async def _close_pw(self) -> None:
        self._page = None
        self._context = None
        if self._browser is not None:
            try:
                await self._browser.close()
            except Exception:
                pass
            self._browser = None
        if self._pw is not None:
            try:
                await self._pw.stop()
            except Exception:
                pass
            self._pw = None
        self._refs.clear()

    async def close(self) -> None:
        """Stop the Playwright driver without Browser.close (CDP would quit Chrome)."""
        self._page = None
        self._context = None
        self._browser = None
        if self._pw is not None:
            try:
                await self._pw.stop()
            except Exception:
                pass
            self._pw = None
        self._refs.clear()

    async def _require_page(self) -> ActionResult | None:
        page = self._page
        if page is None:
            return ActionResult(
                ok=False,
                output="Browser not connected. Call open or relaunch first.",
                data={"code": "NOT_CONNECTED"},
            )
        try:
            page.set_default_timeout(CLICK_TIMEOUT_MS)
            page.set_default_navigation_timeout(NAV_TIMEOUT_MS)
        except Exception:
            pass
        self._bind_dialog_guard(page)
        return None

    def _bind_dialog_guard(self, page: Any) -> None:
        """Auto-dismiss blocking native JS dialogs so CDP calls do not wedge."""
        if getattr(page, "_arelis_dialog_bound", False):
            return
        on_fn = getattr(page, "on", None)
        if not callable(on_fn):
            return

        async def _on_dialog(dialog: Any) -> None:
            dtype = str(getattr(dialog, "type", "") or "").lower()
            msg = str(getattr(dialog, "message", "") or "").strip()
            if msg:
                self._last_dialog = f"{dtype or 'dialog'}: {msg[:160]}"
            try:
                if dtype == "beforeunload":
                    await dialog.accept()
                else:
                    await dialog.dismiss()
            except Exception:
                # Dialog may already be closed by the page.
                pass

        try:
            on_fn("dialog", _on_dialog)
            page._arelis_dialog_bound = True
        except Exception:
            # Test fakes may not implement event listeners.
            pass

    def _fail_keep_or_drop(self, exc: BaseException) -> ActionResult:
        if _is_cdp_dead(exc):
            self._page = None
        return _playwright_fail(exc)

    async def open_url_os(self, url: str, browser: str = "chrome") -> ActionResult:
        from arelis.browser import launch as launch_mod

        ok, output, data = launch_mod.open_url_in_browser(url, browser)
        return ActionResult(ok=ok, output=output, data=dict(data))
