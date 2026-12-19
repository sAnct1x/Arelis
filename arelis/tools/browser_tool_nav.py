"""Navigation, tab, search, reserve, maps, wait, and watch handlers for BrowserTool."""

from __future__ import annotations

import sys
from typing import Any

from arelis.browser.aliases import resolve_target
from arelis.tools.base import ToolResult


def _to_tool(result: Any) -> ToolResult:
    return ToolResult(
        ok=bool(result.ok),
        output=str(result.output),
        data=dict(result.data or {}),
    )


async def ensure_browser(tool: Any, browser: str, private: bool) -> ToolResult:
    if tool._playwright_missing:
        return ToolResult(
            ok=False,
            output=(
                "Playwright is not installed, so this session cannot "
                "drive or read the page. Open still works via the OS. "
                "Install: pip install -e \".[browser]\" && playwright "
                "install chromium firefox"
            ),
            data={"code": "NO_PLAYWRIGHT"},
        )
    ensured = await tool.session.ensure(browser, private=private, relaunch=False)
    mode = str((ensured.data or {}).get("mode") or "")
    if ensured.ok:
        kind = (
            "browser_attach"
            if mode == "attach"
            else "browser_launch"
            if mode in {"launch", "firefox", "firefox_private", "fake"}
            else "browser_connect"
        )
        tool._emit(kind, browser=tool.session.last_browser or browser, mode=mode)
    res = _to_tool(ensured)
    if not res.ok and str((res.data or {}).get("code") or "") == "NO_PLAYWRIGHT":
        tool._playwright_missing = True
    return res


async def revive_once(
    tool: Any, browser: str, private: bool, prior: ToolResult
) -> bool:
    """One auto-relaunch of her Chrome after mid-turn CDP death. Not OS-open."""
    code = str((prior.data or {}).get("code") or "")
    if prior.ok or code not in {"CDP_DEAD", "CDP_TIMEOUT"}:
        return False
    # Connect budget was already spent; do not kill Chrome and retry attach.
    if str((prior.data or {}).get("reason") or "") == "connect_refused":
        return False
    if tool._revived:
        return False
    tool._revived = True
    tool._emit(
        "browser_relaunch_auto",
        browser=browser,
        reason=code,
    )
    relaunched = await tool.session.ensure(
        browser, private=private, relaunch=True
    )
    tool._emit(
        "browser_relaunch",
        browser=tool.session.last_browser or browser,
        ok=relaunched.ok,
        auto=True,
    )
    return bool(relaunched.ok)


async def open_or_navigate(
    tool: Any,
    action: str,
    target: str,
    *,
    browser: str,
    private: bool,
    already_ensured: bool = False,
    prefix: str = "",
    want_snapshot: bool = False,
) -> ToolResult:
    """CDP open/navigate (used after relaunch, or for action=navigate)."""
    mod = sys.modules.get("arelis.tools.browser_tool")
    resolve_fn = (
        getattr(mod, "resolve_target", resolve_target) if mod is not None else resolve_target
    )
    url, err = resolve_fn(target, aliases=tool.aliases)
    if err or not url:
        return ToolResult(ok=False, output=err or "Missing url.")

    if already_ensured:
        ensured = ToolResult(ok=True, output=prefix or "Connected.")
    else:
        ensured = await tool._ensure(browser, private)
        if not ensured.ok:
            code = str((ensured.data or {}).get("code") or "")
            if action == "open" and code in {
                "NO_PLAYWRIGHT",
                "CDP_TIMEOUT",
                "CDP_DEAD",
            }:
                opened = await tool.session.open_url_os(url, browser)
                if opened.ok:
                    data = dict(opened.data or {})
                    data["mode"] = str(data.get("mode") or "os_open")
                    data["code"] = code
                    extra = (
                        " Opened in her window without page control "
                        f"({code}). Read/click/screenshot need Playwright."
                    )
                    return ToolResult(
                        ok=True,
                        output=(opened.output or "").rstrip() + extra,
                        data=data,
                    )
            if code != "PROFILE_LOCKED":
                return ensured
            # navigate needs CDP — relaunch once, then continue.
            tool._emit(
                "browser_relaunch_auto",
                browser=browser,
                url=url,
                reason="PROFILE_LOCKED",
            )
            relaunched = await tool.session.ensure(
                browser, private=private, relaunch=True
            )
            tool._emit(
                "browser_relaunch",
                browser=tool.session.last_browser or browser,
                ok=relaunched.ok,
                auto=True,
            )
            if not relaunched.ok:
                fail = _to_tool(relaunched)
                fail.output = (
                    ensured.output
                    + "\n\nAuto-relaunch failed:\n"
                    + fail.output
                )
                data = dict(fail.data or {})
                data["code"] = str(data.get("code") or "RELAUNCH_FAILED")
                data["prior_code"] = "PROFILE_LOCKED"
                fail.data = data
                return fail
            ensured = _to_tool(relaunched)

    if action == "open":
        result = await tool.session.open_url(url)
    else:
        result = await tool.session.navigate(url)
    tool._emit(f"browser_{action}", url=url, ok=result.ok)
    if not result.ok:
        return _to_tool(result)

    parts: list[str] = []
    from arelis.browser.launch import first_run_note, mark_intro_shown

    sign_in = first_run_note(fresh=tool.session.fresh_profile)
    if sign_in:
        # Chat shows this once via data["intro"]. It must not sit in
        # front of the page receipt, or an empty reply keeps the
        # welcome sentence and drops title and heading.
        mark_intro_shown()
    if prefix or (ensured.output and already_ensured):
        note = (prefix or ensured.output or "").strip()
        if note:
            parts.append(note)
    parts.append(result.output)
    # open = show the page. A full snapshot is a phone book of footer
    # links; the 7B then recites it. Snapshot on navigate (click prep), or
    # compact snapshot when the caller opted in via snapshot=True.
    if action != "open" or want_snapshot:
        snap = await tool.session.snapshot(
            max_chars=1600 if action == "open" else None
        )
        if snap.ok:
            parts.append(snap.output)
        data = dict(result.data)
        data["snapshot"] = bool(snap.ok)
    else:
        data = dict(result.data)
        data["snapshot"] = False
    if sign_in:
        data["intro"] = sign_in
    landed = str(data.get("url") or "")
    from arelis.browser.walls import login_redirected_signed_in, nav_landed_note

    if login_redirected_signed_in(url, landed):
        data["signed_in"] = True
        note = nav_landed_note(url, landed)
        if note and note not in "\n\n".join(parts):
            parts.append(note)
    return ToolResult(ok=True, output="\n\n".join(parts), data=data)


async def run_nav_action(
    tool: Any,
    action: str,
    browser: str,
    private: bool,
    invented_note: str,
    kwargs: dict[str, Any],
) -> ToolResult | None:
    """Dispatch navigation, reading, search, reserve, maps, wait, and watch actions."""
    if action == "relaunch":
        ensured = await tool.session.ensure(
            browser, private=private, relaunch=True
        )
        tool._emit(
            "browser_relaunch",
            browser=tool.session.last_browser or browser,
            ok=ensured.ok,
        )
        if not ensured.ok:
            return _to_tool(ensured)
        target = str(kwargs.get("url") or kwargs.get("target") or "").strip()
        if not target:
            return _to_tool(ensured)
        return await tool._open_or_navigate(
            "open",
            target,
            browser=browser,
            private=private,
            already_ensured=True,
            prefix=ensured.output,
        )

    if action == "snapshot":
        ensured = await tool._ensure(browser, private)
        if not ensured.ok:
            if await tool._revive_once(browser, private, ensured):
                ensured = await tool._ensure(browser, private)
        if not ensured.ok:
            if invented_note:
                return ToolResult(
                    ok=False,
                    output=invented_note + "\n" + (ensured.output or ""),
                    data=dict(ensured.data or {}),
                )
            return ensured
        result = await tool.session.snapshot(
            focus=str(kwargs.get("focus") or "").strip()
        )
        if not result.ok and await tool._revive_once(
            browser, private, _to_tool(result)
        ):
            result = await tool.session.snapshot(
                focus=str(kwargs.get("focus") or "").strip()
            )
        tool._emit("browser_snapshot", ok=result.ok)
        res = _to_tool(result)
        if invented_note:
            return ToolResult(
                ok=res.ok,
                output=invented_note + "\n" + (res.output or ""),
                data=dict(res.data or {}),
            )
        return res

    if action == "read":
        ensured = await tool._ensure(browser, private)
        if not ensured.ok:
            return ensured
        result = await tool.session.read()
        tool._emit("browser_read", ok=result.ok)
        return _to_tool(result)

    if action == "tabs":
        ensured = await tool._ensure(browser, private)
        if not ensured.ok:
            return ensured
        raw_select = kwargs.get("select")
        if raw_select is None or str(raw_select).strip() == "":
            sel: int | str | None = None
        elif isinstance(raw_select, bool):
            sel = None
        elif isinstance(raw_select, int):
            sel = raw_select
        else:
            sel = str(raw_select).strip()
        tab_op = str(kwargs.get("tab") or kwargs.get("op") or "").strip().lower()
        tab_url = str(kwargs.get("url") or kwargs.get("target") or "").strip()
        result = await tool.session.tabs(select=sel, op=tab_op, url=tab_url)
        tool._emit("browser_tabs", ok=result.ok)
        return _to_tool(result)

    if action == "wait":
        ensured = await tool._ensure(browser, private)
        if not ensured.ok:
            return ensured
        want_url = str(kwargs.get("url") or kwargs.get("target") or "").strip()
        want_text = str(kwargs.get("text") or "").strip()
        want_heading = str(kwargs.get("heading") or "").strip()
        from arelis.browser.wait_for import has_wait_needle

        has = has_wait_needle(
            url=want_url, text=want_text, heading=want_heading
        )
        seconds_raw = kwargs.get("seconds")
        try:
            seconds = float(
                seconds_raw
                if seconds_raw is not None and seconds_raw != ""
                else (8.0 if has else 1.0)
            )
        except (TypeError, ValueError):
            seconds = 8.0 if has else 1.0
        result = await tool.session.wait(
            seconds, url=want_url, text=want_text, heading=want_heading
        )
        tool._emit(
            "browser_wait",
            ok=result.ok,
            hit=bool((result.data or {}).get("hit")),
        )
        if not result.ok or not has:
            return _to_tool(result)
        snap = await tool.session.snapshot()
        parts = [result.output]
        if snap.ok:
            parts.append(snap.output)
        data = dict(result.data or {})
        data["snapshot"] = bool(snap.ok)
        return ToolResult(ok=True, output="\n\n".join(parts), data=data)

    if action == "back":
        ensured = await tool._ensure(browser, private)
        if not ensured.ok:
            return ensured
        result = await tool.session.back()
        tool._emit("browser_back", ok=result.ok)
        return _to_tool(result)

    if action == "forward":
        ensured = await tool._ensure(browser, private)
        if not ensured.ok:
            return ensured
        result = await tool.session.forward()
        tool._emit("browser_forward", ok=result.ok)
        return _to_tool(result)

    if action == "reload":
        ensured = await tool._ensure(browser, private)
        if not ensured.ok:
            return ensured
        result = await tool.session.reload()
        tool._emit("browser_reload", ok=result.ok)
        return _to_tool(result)

    if action == "watch":
        ensured = await tool._ensure(browser, private)
        if not ensured.ok:
            return ensured
        from arelis.browser.wait_for import has_wait_needle

        want_url = str(kwargs.get("url") or kwargs.get("target") or "").strip()
        want_text = str(kwargs.get("text") or "").strip()
        want_heading = str(kwargs.get("heading") or "").strip()
        if not has_wait_needle(
            url=want_url, text=want_text, heading=want_heading
        ):
            return ToolResult(
                ok=False,
                output="watch needs url, text, or heading to poll for.",
            )
        result = await tool.session.watch(
            url=want_url, text=want_text, heading=want_heading
        )
        tool._emit(
            "browser_watch",
            ok=result.ok,
            hit=bool((result.data or {}).get("hit")),
        )
        return _to_tool(result)

    if action == "search":
        query = str(
            kwargs.get("query")
            or kwargs.get("text")
            or kwargs.get("destination")
            or kwargs.get("url")
            or kwargs.get("target")
            or ""
        ).strip()
        if not query:
            return ToolResult(
                ok=False,
                output="search needs query (what to look up).",
            )
        from arelis.browser.search import infer_search_site, search_url

        site = infer_search_site(
            query=query,
            site=str(kwargs.get("site") or ""),
            current_url=tool.session.tab_url(),
        )
        url = search_url(query, site=site)
        opened = await tool._open_or_navigate(
            "open", url, browser=browser, private=private
        )
        if not opened.ok and await tool._revive_once(browser, private, opened):
            opened = await tool._open_or_navigate(
                "open", url, browser=browser, private=private
            )
        tool._emit("browser_search", query=query, site=site, ok=opened.ok)
        if not opened.ok:
            return opened
        await tool.session.settle()
        tab = await tool.session.read()
        extra_parts = [f"Search ({site}): {query}"]
        if tab.ok and (tab.output or "").strip():
            extra_parts.append(tab.output.strip())
        snap = await tool.session.snapshot(focus="results")
        if snap.ok and (snap.output or "").strip():
            extra_parts.append(snap.output.strip())
        extra_parts.append(
            "Answer from this tab. Click a result by text, or "
            "click(nth=1) for the first one. Add to cart is fine. "
            "Stop before Checkout / Pay / Buy now."
        )
        extra = "\n\n" + "\n\n".join(extra_parts)
        data = dict(opened.data or {})
        data.update({"search_url": url, "query": query, "site": site})
        return ToolResult(
            ok=True,
            output=(opened.output or "").rstrip() + extra,
            data=data,
        )

    if action == "reserve":
        place = str(
            kwargs.get("place")
            or kwargs.get("query")
            or kwargs.get("destination")
            or kwargs.get("url")
            or kwargs.get("target")
            or kwargs.get("text")
            or ""
        ).strip()
        if not place:
            return ToolResult(
                ok=False,
                output="reserve needs place (restaurant or venue).",
            )
        from arelis.browser.reserve import (
            normalize_date,
            normalize_reserve_site,
            normalize_time,
            party_cap_note,
            reserve_url,
            resolve_party,
        )

        site = normalize_reserve_site(str(kwargs.get("site") or "opentable"))
        party = resolve_party(kwargs.get("party"), kwargs.get("covers"))
        date = normalize_date(str(kwargs.get("date") or ""))
        clock = normalize_time(str(kwargs.get("time") or ""))
        url = reserve_url(
            place, site=site, party=party, date=date or "", time=clock or ""
        )
        opened = await tool._open_or_navigate(
            "open", url, browser=browser, private=private
        )
        tool._emit(
            "browser_reserve",
            place=place,
            site=site,
            ok=opened.ok,
        )
        if not opened.ok:
            return opened
        filled: list[str] = [f"place={place}", f"party={party}", f"site={site}"]
        if date:
            filled.append(f"date={date}")
        if clock:
            filled.append(f"time={clock}")
        guest = str(kwargs.get("name") or "").strip()
        phone = str(kwargs.get("phone") or "").strip()
        notes = str(kwargs.get("notes") or "").strip()
        extra_bits: list[str] = [
            "",
            "Reservation search: " + ", ".join(filled) + ".",
            "I filled party / date / time in the URL where the site allows it.",
        ]
        if guest or phone or notes:
            extra_bits.append(
                "After you pick a time, type remaining non-secret fields "
                "(name/phone/notes). I do not type passwords or card numbers."
            )
        extra_bits.append(
            "You click Book / Reserve / Confirm. I stop on that screen."
        )
        cap = party_cap_note(kwargs.get("party"), kwargs.get("covers"))
        if cap:
            extra_bits.append(cap)
        extra = "\n".join(extra_bits)
        data = dict(opened.data or {})
        data.update(
            {
                "reserve_url": url,
                "place": place,
                "site": site,
                "party": party,
                "date": date or "",
                "time": clock or "",
                "name": guest,
                "phone": phone,
                "notes": notes,
            }
        )
        return ToolResult(
            ok=True,
            output=(opened.output or "").rstrip() + extra,
            data=data,
        )

    if action == "maps":
        dest = str(
            kwargs.get("destination")
            or kwargs.get("query")
            or kwargs.get("url")
            or kwargs.get("target")
            or kwargs.get("text")
            or ""
        ).strip()
        if not dest:
            return ToolResult(
                ok=False,
                output="maps needs destination (a place or address).",
            )
        from arelis.browser.maps import maps_directions_url, maps_phone_link

        origin = str(kwargs.get("origin") or "").strip()
        mode = str(kwargs.get("mode") or kwargs.get("travelmode") or "driving")
        url = maps_directions_url(dest, origin=origin, mode=mode)
        phone = maps_phone_link(dest, mode=mode)
        opened = await tool._open_or_navigate(
            "open", url, browser=browser, private=private
        )
        tool._emit(
            "browser_maps",
            destination=dest,
            ok=opened.ok,
        )
        if not opened.ok:
            return opened
        extra = (
            f"\n\nPhone link (starts from the phone's GPS):\n{phone}\n"
            "If they asked to text it, call send_sms with this link. "
            "Allow still applies."
        )
        data = dict(opened.data or {})
        data.update(
            {
                "maps_url": url,
                "phone_link": phone,
                "destination": dest,
                "origin": origin,
                "mode": mode,
            }
        )
        return ToolResult(
            ok=True,
            output=(opened.output or "").rstrip() + extra,
            data=data,
        )

    if action == "open":
        target = str(kwargs.get("url") or kwargs.get("target") or "").strip()
        return await tool._open_or_navigate(
            "open",
            target,
            browser=browser,
            private=private,
            want_snapshot=bool(kwargs.get("snapshot")),
        )

    if action == "navigate":
        target = str(kwargs.get("url") or kwargs.get("target") or "").strip()
        return await tool._open_or_navigate(
            action, target, browser=browser, private=private
        )

    return None
