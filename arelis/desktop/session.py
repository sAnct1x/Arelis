"""Facade: launch, windows, type, UIA snapshot, screenshot."""

from __future__ import annotations

import asyncio
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from arelis.browser.hold import cooperative_wait
from arelis.desktop.aliases import resolve_app
from arelis.desktop.input import (
    click_xy,
    cursor_pos,
    dblclick_xy,
    drag_xy,
    hover_xy,
    mouse_moved_since,
    press_hotkey,
    press_key,
    right_click_xy,
    scroll,
    type_text,
)
from arelis.desktop.launch import open_app
from arelis.desktop.pixels import (
    format_screens,
    grab_screen,
    grab_window,
    list_screens,
    looks_like_monitor_token,
    resolve_screen,
)
from arelis.desktop.sanctuary import refuse_secret_type
from arelis.desktop.snapshot import (
    DeskRef,
    find_ref,
    read_window,
    snapshot_window,
    uia_available,
)
from arelis.desktop.walls import YOUR_TURN, Wall, label_wall, wall_message
from arelis.desktop.windows import (
    arrange_window,
    focus_window,
    foreground_hwnd,
    foreground_title,
    format_windows,
    list_windows,
    match_reader_window,
    match_window,
)
from arelis.paths import display_path

_MEDIA_KEYS = frozenset(
    {
        "playpause",
        "play_pause",
        "media_play_pause",
        "nexttrack",
        "next_track",
        "prevtrack",
        "prev_track",
        "volumeup",
        "volume_up",
        "volumedown",
        "volume_down",
        "volumemute",
        "mute",
    }
)


@dataclass
class DeskResult:
    ok: bool
    output: str
    data: dict[str, Any] = field(default_factory=dict)


class DesktopSession:
    def __init__(self, *, aliases: dict[str, str] | None = None) -> None:
        self.aliases = dict(aliases or {})
        self.refs: dict[str, DeskRef] = {}
        self._hands_origin: tuple[int, int] | None = None

    def _hands(self) -> DeskResult | None:
        if sys.platform != "win32":
            return None
        try:
            if self._hands_origin is None:
                self._hands_origin = cursor_pos()
                return None
            if mouse_moved_since(self._hands_origin):
                self._hands_origin = cursor_pos()
                from arelis.browser.hold import set_paused

                set_paused(True)
                return DeskResult(
                    ok=False,
                    output=wall_message("hands"),
                    data={"code": YOUR_TURN, "wall": "hands"},
                )
        except Exception:
            return None
        self._hands_origin = cursor_pos()
        return None

    def reset_hands(self) -> None:
        """Snap cursor origin so prior human moves do not pause a new turn."""
        if sys.platform != "win32":
            self._hands_origin = None
            return
        try:
            self._hands_origin = cursor_pos()
        except Exception:
            # Headless / cursorless session: leave cursor origin unset.
            self._hands_origin = None

    def _sync_hands_origin(self) -> None:
        """Record cursor position after our own pointer action so _hands() does not self-trip."""
        if sys.platform != "win32":
            return
        try:
            self._hands_origin = cursor_pos()
        except Exception:
            # Cursor query unavailable (e.g. headless session); leave hands origin as-is.
            return

    def _label_wall(self, label: str) -> DeskResult | None:
        hit = label_wall(label, window_title=foreground_title())
        if hit is None:
            return None
        return _wall_result(hit)

    def _with_quick_snapshot(self, base: DeskResult, *, max_chars: int = 1600) -> DeskResult:
        """Append a compact UIA snapshot when available so the next step needs no extra round."""
        if not base.ok or not uia_available():
            return base
        text, refs, err = snapshot_window()
        if err or not refs:
            return base
        self.refs = refs
        title = foreground_title()
        head = f"window: {title}\n" if title else ""
        snap_out = (head + text).strip()
        if len(snap_out) > max_chars:
            snap_out = snap_out[: max_chars - 20] + "\n…(snapshot truncated)"
        data = dict(base.data or {})
        data["snapshot"] = True
        data["refs"] = list(refs)
        if title and "title" not in data:
            data["title"] = title
        return DeskResult(
            ok=True,
            output=f"{base.output}\n\n{snap_out}",
            data=data,
        )

    async def _wait_for_open_window(self, target: str, prev_hwnd: int, receipt: str) -> None:
        """Settle quickly on an already-focused window, or poll up to ~1.6s for a cold launch."""
        if receipt.startswith("Focused ") or sys.platform != "win32" or not prev_hwnd:
            await cooperative_wait(0.05)
            return
        key, _ = resolve_app(target, aliases=self.aliases)
        for _ in range(20):
            await cooperative_wait(0.08)
            cur = foreground_hwnd()
            if cur and cur != prev_hwnd:
                return
            hit = match_window(target) or (match_window(key) if key else None)
            if hit is not None and hit.hwnd != prev_hwnd:
                focus_window(hit.hwnd)
                return

    async def open(self, target: str, *, quick_snapshot: bool = True) -> DeskResult:
        prev_hwnd = foreground_hwnd() if sys.platform == "win32" else 0
        receipt, err = open_app(target, aliases=self.aliases)
        if err:
            return DeskResult(ok=False, output=err)
        self.refs.clear()
        out = receipt or "Opened."
        await self._wait_for_open_window(target, prev_hwnd, out)
        # Windows 11 Notepad activates any existing window on its open user
        # document tab; open a fresh blank tab so typing never overwrites it.
        if (target or "").strip().lower() in {"notepad", "notepad.exe"} and out.startswith(
            "Focused "
        ):
            title = out[len("Focused ") :].rstrip(".").strip().lower()
            if title and "untitled" not in title and title != "notepad":
                await cooperative_wait(0.15)
                await press_hotkey("ctrl+n")
                await cooperative_wait(0.2)
                out = "Opened a new Notepad tab."
        res = DeskResult(ok=True, output=out, data={"target": target})
        return self._with_quick_snapshot(res) if quick_snapshot else res

    async def windows(self) -> DeskResult:
        rows = list_windows()
        return DeskResult(
            ok=True,
            output=format_windows(rows),
            data={"count": len(rows)},
        )

    async def focus(self, target: str, *, quick_snapshot: bool = True) -> DeskResult:
        key, _ = resolve_app(target, aliases=self.aliases)
        hit = match_window(target) or match_window(key or "")
        if hit is None:
            return DeskResult(ok=False, output=_no_window_message(target))
        if not focus_window(hit.hwnd):
            return DeskResult(ok=False, output=f"Could not focus {hit.title!r}.")
        self.refs.clear()
        res = DeskResult(ok=True, output=f"Focused {hit.title}.", data={"title": hit.title})
        return self._with_quick_snapshot(res) if quick_snapshot else res

    async def arrange(
        self, layout: str, *, target: str = "", quick_snapshot: bool = True
    ) -> DeskResult:
        mode = (layout or "").strip().lower().replace("-", "_")
        hwnd = 0
        title = ""
        if target.strip():
            key, _ = resolve_app(target, aliases=self.aliases)
            hit = match_window(target) or match_window(key or "")
            if hit is None:
                return DeskResult(ok=False, output=_no_window_message(target))
            hwnd = hit.hwnd
            title = hit.title
            if mode != "minimize":
                focus_window(hwnd)
        else:
            hwnd = foreground_hwnd()
            title = foreground_title()
        if not hwnd:
            return DeskResult(ok=False, output="No focused window to arrange.")
        if not arrange_window(hwnd, mode):
            return DeskResult(ok=False, output=f"Could not {mode} {title or 'window'!r}.")
        self.refs.clear()
        past = {
            "maximize": "Maximized",
            "minimize": "Minimized",
            "restore": "Restored",
            "snap_left": "Snapped left",
            "left": "Snapped left",
            "snap_right": "Snapped right",
            "right": "Snapped right",
        }.get(mode, "Arranged")
        shown = f" {title}" if title else ""
        res = DeskResult(
            ok=True,
            output=f"{past}{shown}.",
            data={"title": title, "layout": mode},
        )
        if mode == "minimize" or not quick_snapshot:
            return res
        return self._with_quick_snapshot(res)

    async def snapshot(self) -> DeskResult:
        text, refs, err = snapshot_window()
        if err:
            if not uia_available():
                grabbed = await self.screenshot()
                if grabbed.ok:
                    grabbed.output = (
                        "Named controls unavailable; grabbed the screen instead.\n"
                        + grabbed.output
                    )
                    grabbed.data = dict(grabbed.data or {})
                    grabbed.data["fallback"] = "screenshot"
                return grabbed
            return DeskResult(ok=False, output=err)
        self.refs = refs
        title = foreground_title()
        head = f"window: {title}\n" if title else ""
        return DeskResult(
            ok=True,
            output=head + text,
            data={"title": title, "refs": list(refs)},
        )

    async def read(self) -> DeskResult:
        text = read_window(self.refs)
        title = foreground_title()
        return DeskResult(
            ok=True,
            output=(f"window: {title}\n{text}" if title else text),
            data={"title": title},
        )

    async def type_into(
        self,
        text: str,
        *,
        into: str = "",
        ref: str = "",
        clear: bool = False,
        quick_snapshot: bool = True,
    ) -> DeskResult:
        hands = self._hands()
        if hands is not None:
            return hands
        secret = refuse_secret_type(into=into, name="")
        if secret:
            from arelis.browser.hold import set_paused

            set_paused(True)
            return DeskResult(
                ok=False,
                output=secret,
                data={"code": "SECRET_FIELD", "wall": "password"},
            )
        target = find_ref(self.refs, ref=ref, text=into)
        if target is None and (ref or into):
            snapped = await self.snapshot()
            if snapped.ok:
                target = find_ref(self.refs, ref=ref, text=into)
        if target is not None:
            if target.is_password:
                from arelis.browser.hold import set_paused

                set_paused(True)
                return DeskResult(
                    ok=False,
                    output=refuse_secret_type(is_password=True) or "",
                    data={"code": "SECRET_FIELD", "wall": "password"},
                )
            wall = self._label_wall(target.name)
            if wall is not None:
                return wall
            await click_xy(target.x, target.y)
            self._sync_hands_origin()
            should_select_all = clear or (
                bool(target.value)
                and target.role in {"edit", "combo"}
                and "\n" not in target.value
                and len(target.value) <= 160
                and target.h < 64
            )
            if should_select_all:
                await press_hotkey("ctrl+a")
        submit_after = text.endswith("\n") and "\n" not in text[:-1]
        payload = text[:-1] if submit_after else text
        try:
            if payload:
                await type_text(payload)
            if submit_after:
                await press_key("enter")
        except Exception as exc:
            return DeskResult(ok=False, output=str(exc))
        res = DeskResult(
            ok=True,
            output="Typed and submitted." if submit_after else "Typed.",
            data={"label": into or ref, "submitted": submit_after},
        )
        if submit_after and quick_snapshot:
            self.refs.clear()
            return self._with_quick_snapshot(res)
        if submit_after:
            self.refs.clear()
        return res

    async def press(self, key: str) -> DeskResult:
        normalized = (key or "").strip().lower().replace("-", "_")
        if normalized not in _MEDIA_KEYS:
            hands = self._hands()
            if hands is not None:
                return hands
        wall = self._label_wall(key)
        if wall is not None:
            return wall
        err = await press_key(key)
        if err:
            return DeskResult(ok=False, output=err)
        return DeskResult(ok=True, output=f"Pressed {key}.")

    async def hotkey(self, combo: str) -> DeskResult:
        hands = self._hands()
        if hands is not None:
            return hands
        wall = self._label_wall(combo)
        if wall is not None:
            return wall
        err = await press_hotkey(combo)
        if err:
            return DeskResult(ok=False, output=err)
        return DeskResult(ok=True, output=f"Pressed {combo}.")

    async def dblclick(
        self,
        *,
        ref: str = "",
        text: str = "",
        nth: int = 0,
        x: float | None = None,
        y: float | None = None,
        pixel_ok: bool = False,
    ) -> DeskResult:
        return await self.click(
            ref=ref,
            text=text,
            nth=nth,
            x=x,
            y=y,
            pixel_ok=pixel_ok,
            verb="dblclick",
        )

    async def right_click(
        self,
        *,
        ref: str = "",
        text: str = "",
        nth: int = 0,
        x: float | None = None,
        y: float | None = None,
        pixel_ok: bool = False,
    ) -> DeskResult:
        return await self.click(
            ref=ref,
            text=text,
            nth=nth,
            x=x,
            y=y,
            pixel_ok=pixel_ok,
            verb="right_click",
        )

    async def hover(
        self,
        *,
        ref: str = "",
        text: str = "",
        nth: int = 0,
        x: float | None = None,
        y: float | None = None,
        pixel_ok: bool = False,
    ) -> DeskResult:
        return await self.click(
            ref=ref,
            text=text,
            nth=nth,
            x=x,
            y=y,
            pixel_ok=pixel_ok,
            verb="hover",
        )

    async def drag(
        self,
        *,
        ref: str = "",
        text: str = "",
        to: str = "",
        x: float | None = None,
        y: float | None = None,
        to_x: float | None = None,
        to_y: float | None = None,
        pixel_ok: bool = False,
        quick_snapshot: bool = True,
    ) -> DeskResult:
        hands = self._hands()
        if hands is not None:
            return hands
        if x is not None and y is not None and to_x is not None and to_y is not None:
            if not pixel_ok:
                from arelis.desktop.pixels import xy_refused

                return DeskResult(ok=False, output=xy_refused(), data={"code": "PIXEL_GATE"})
            await drag_xy(x, y, to_x, to_y)
            self._sync_hands_origin()
            return DeskResult(ok=True, output="Dragged.")
        if not self.refs:
            snapped = await self.snapshot()
            if not snapped.ok:
                return snapped
        src = find_ref(self.refs, ref=ref, text=text)
        dst = find_ref(self.refs, ref=to, text=to) if to else None
        if (src is None or (to and dst is None)) and self.refs:
            snapped = await self.snapshot()
            if snapped.ok:
                src = find_ref(self.refs, ref=ref, text=text)
                dst = find_ref(self.refs, ref=to, text=to) if to else None
        if src is None:
            return DeskResult(ok=False, output="No matching source control for drag.")
        x1, y1 = src.x, src.y
        if dst is not None:
            x2, y2 = dst.x, dst.y
            label = f"{src.name} to {dst.name}"
        elif to_x is not None and to_y is not None:
            if not pixel_ok:
                from arelis.desktop.pixels import xy_refused

                return DeskResult(ok=False, output=xy_refused(), data={"code": "PIXEL_GATE"})
            x2, y2 = to_x, to_y
            label = src.name
        else:
            return DeskResult(ok=False, output="drag needs to= target ref/text or to_x/to_y.")
        wall = self._label_wall(src.name) or (self._label_wall(dst.name) if dst else None)
        if wall is not None:
            return wall
        await drag_xy(x1, y1, x2, y2)
        self._sync_hands_origin()
        self.refs.clear()
        res = DeskResult(ok=True, output=f"Dragged {label}.", data={"label": label})
        return self._with_quick_snapshot(res) if quick_snapshot else res

    async def click(
        self,
        *,
        ref: str = "",
        text: str = "",
        nth: int = 0,
        x: float | None = None,
        y: float | None = None,
        pixel_ok: bool = False,
        verb: str = "click",
        quick_snapshot: bool = True,
    ) -> DeskResult:
        hands = self._hands()
        if hands is not None:
            return hands
        label = text
        pointer_fn = {
            "dblclick": dblclick_xy,
            "right_click": right_click_xy,
            "hover": hover_xy,
        }.get(verb, click_xy)
        past_verb = {
            "dblclick": "Double-clicked",
            "right_click": "Right-clicked",
            "hover": "Hovered",
        }.get(verb, "Clicked")
        if x is not None and y is not None:
            if not pixel_ok:
                from arelis.desktop.pixels import xy_refused

                return DeskResult(ok=False, output=xy_refused(), data={"code": "PIXEL_GATE"})
            if verb != "hover":
                wall = self._label_wall(label)
                if wall is not None:
                    return wall
            await pointer_fn(x, y)
            self._sync_hands_origin()
            return DeskResult(ok=True, output=f"{past_verb}.", data={"label": label})
        if not self.refs:
            snapped = await self.snapshot()
            if not snapped.ok:
                return snapped
        hit = find_ref(self.refs, ref=ref, text=text, nth=nth)
        if hit is None and self.refs:
            snapped = await self.snapshot()
            if snapped.ok:
                hit = find_ref(self.refs, ref=ref, text=text, nth=nth)
        if hit is None:
            ocr_hit = await self._ocr_click_fallback(text, nth=nth)
            if ocr_hit is not None:
                sx, sy, matched_label = ocr_hit
                if verb != "hover":
                    wall = self._label_wall(matched_label) or self._label_wall(text)
                    if wall is not None:
                        return wall
                await pointer_fn(sx, sy)
                self._sync_hands_origin()
                self.refs.clear()
                return DeskResult(
                    ok=True,
                    output=f"{past_verb} {matched_label!r} (OCR).",
                    data={"label": matched_label, "via": "ocr"},
                )
            from arelis.browser.hold import set_paused

            set_paused(True)
            return DeskResult(
                ok=False,
                output="No matching control. Snapshot again, or screenshot then vision.",
                data={"code": YOUR_TURN, "wall": "stuck"},
            )
        if verb != "hover":
            wall = self._label_wall(hit.name)
            if wall is not None:
                return wall
            if hit.is_password:
                from arelis.browser.hold import set_paused

                set_paused(True)
                return DeskResult(
                    ok=False,
                    output=wall_message("password"),
                    data={"code": "SECRET_FIELD", "wall": "password"},
                )
        await pointer_fn(hit.x, hit.y)
        self._sync_hands_origin()
        res = DeskResult(
            ok=True, output=f"{past_verb} {hit.name}.", data={"label": hit.name}
        )
        if verb != "hover":
            self.refs.clear()
            if quick_snapshot:
                return self._with_quick_snapshot(res)
        return res

    async def _ocr_click_fallback(
        self, text: str, *, nth: int = 0
    ) -> tuple[float, float, str] | None:
        """Grab the foreground window on the caller thread, then OCR off-thread."""
        query = (text or "").strip()
        if not query or sys.platform != "win32":
            return None
        from arelis.desktop.ocr_click import find_text_in_image, window_rect
        from arelis.tools.ocr import tesseract_available

        if not tesseract_available():
            return None
        hwnd = foreground_hwnd()
        rect = window_rect(hwnd)
        if rect is None:
            return None
        handle = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        tmp = Path(handle.name)
        handle.close()
        try:
            grab_window(hwnd, dest=tmp)
            return await asyncio.to_thread(find_text_in_image, tmp, rect, query, nth=nth)
        except Exception:
            # Window grab / OCR fallback is best-effort; fall through to stuck wall.
            return None
        finally:
            tmp.unlink(missing_ok=True)

    async def scroll(self, direction: str = "down", *, amount: int = 3) -> DeskResult:
        hands = self._hands()
        if hands is not None:
            return hands
        await scroll(direction, amount=amount)
        return DeskResult(ok=True, output="Scrolled.")

    async def monitors(self) -> DeskResult:
        rows = list_screens()
        return DeskResult(
            ok=True,
            output=format_screens(rows),
            data={"count": len(rows)},
        )

    async def screenshot(
        self,
        target: str = "",
        *,
        find: str = "",
        reader: Any | None = None,
    ) -> DeskResult:
        raw = (target or "").strip()
        label = "primary monitor"
        try:
            if not raw:
                dest = grab_screen()
            elif looks_like_monitor_token(raw):
                dest = grab_screen(target=raw)
                rows = list_screens()
                hit = resolve_screen(raw, rows)
                if hit is not None:
                    label = f"monitor {hit.index} ({hit.side})"
            else:
                win = match_reader_window(raw)
                if win is not None:
                    dest = grab_window(win.hwnd)
                    label = win.title
                else:
                    return DeskResult(
                        ok=False,
                        output=(
                            f"No window matching {raw!r}. "
                            "Say the title (Kindle, Adobe) or a side "
                            f"(left/right).\nWindows:\n{format_windows(list_windows())}"
                        ),
                    )
        except Exception as exc:
            extra = ""
            if raw and not looks_like_monitor_token(raw):
                extra = f"\nWindows:\n{format_windows(list_windows())}"
            return DeskResult(ok=False, output=f"{exc}{extra}")
        shown = display_path(dest)
        from arelis.look_scratch import note_look_scratch

        note_look_scratch(dest)
        from arelis.desktop.observe import format_observe, look_needles, read_still

        needles = look_needles(find) or look_needles(raw)
        try:
            seen = read_still(dest, needles=needles, ocr=reader)
            read_out = format_observe(seen)
            data = {
                "path": str(dest),
                "target": label,
                "found": list(seen.found),
                "missed": list(seen.missed),
            }
        except Exception as exc:
            read_out = (
                f"Could not read the still ({exc}). "
                "Call vision for a diagram. Do not invent the page."
            )
            data = {"path": str(dest), "target": label}
        return DeskResult(
            ok=True,
            output=(
                f"Screenshot of {label}.\nSaved: {shown}\n{read_out}\n"
                "Answer from that text. Call vision only for a diagram."
            ),
            data=data,
        )

    async def wait(self, seconds: float = 1.0) -> DeskResult:
        cap = max(0.2, min(float(seconds or 1.0), 8.0))
        await cooperative_wait(cap)
        return DeskResult(ok=True, output=f"Waited {cap:.1f}s.")


def _no_window_message(target: str) -> str:
    msg = f"No window matching {target!r}."
    try:
        rows = list_windows()
    except Exception:
        # Listing windows is best-effort only; return the base miss message if enumeration fails.
        return msg
    titles = [str(getattr(r, "title", "") or "").strip() for r in rows]
    titles = [t for t in titles if t]
    if titles:
        msg += f" Open windows: {', '.join(titles[:8])}."
    return msg


def _wall_result(hit: Wall) -> DeskResult:
    from arelis.browser.hold import set_paused

    set_paused(True)
    return DeskResult(
        ok=False,
        output=hit.message,
        data={"code": YOUR_TURN, "wall": hit.kind},
    )
