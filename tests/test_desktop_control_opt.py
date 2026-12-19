"""Tests for Phase 1 & 2 desktop control optimizations (walls, batching, apps, OCR, voice)."""

from __future__ import annotations

import types
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from arelis.browser.hold import is_paused, set_paused
from arelis.core.preflight import user_asked_for_desktop
from arelis.core.tool_subset import turn_round_budget
from arelis.desktop import apps as apps_mod
from arelis.desktop import input as input_mod
from arelis.desktop.ocr_click import OcrBox, find_text_in_image, match_ocr_phrase, parse_tsv_boxes
from arelis.desktop.sanctuary import elevation_label
from arelis.desktop.session import DeskResult, DesktopSession
from arelis.desktop.snapshot import DeskRef
from arelis.desktop.walls import YOUR_TURN, label_wall
from arelis.tools.desktop_tool import DesktopTool
from arelis.tools.policy import (
    action_is_destructive,
    always_pause,
    evaluate_confirm,
    set_confirm_mode,
)


def test_elevation_label_requires_uac_window_for_generic_buttons() -> None:
    assert label_wall("OK", window_title="Save As") is None
    assert label_wall("Yes", window_title="Confirm") is None
    assert label_wall("Allow", window_title="Notepad") is None
    assert not elevation_label("OK", window_title="Settings")

    uac_yes = label_wall("Yes", window_title="User Account Control")
    assert uac_yes is not None and uac_yes.kind == "uac"

    strong = label_wall("Run as administrator", window_title="File Explorer")
    assert strong is not None and strong.kind == "uac"
    assert elevation_label("Elevate")


@pytest.mark.asyncio
async def test_hands_does_not_self_trip_after_click_or_type_but_trips_on_user_move(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pos = [100, 100]
    monkeypatch.setattr("arelis.desktop.session.sys.platform", "win32")
    monkeypatch.setattr("arelis.desktop.session.cursor_pos", lambda: (pos[0], pos[1]))
    monkeypatch.setattr("arelis.desktop.input.cursor_pos", lambda: (pos[0], pos[1]))
    monkeypatch.setattr("arelis.desktop.session.uia_available", lambda: False)
    monkeypatch.setattr("arelis.desktop.session.foreground_title", lambda: "Notepad")

    async def fake_click_xy(x: float, y: float) -> None:
        pos[0], pos[1] = int(x), int(y)

    async def fake_type_text(_text: str) -> None:
        return None

    monkeypatch.setattr("arelis.desktop.session.click_xy", fake_click_xy)
    monkeypatch.setattr("arelis.desktop.session.type_text", fake_type_text)

    session = DesktopSession()
    session.refs = {
        "d1": DeskRef(ref="d1", name="File", role="button", x=450, y=300, w=40, h=20),
        "d2": DeskRef(ref="d2", name="Editor", role="edit", x=600, y=500, w=200, h=100),
    }

    set_paused(False)
    try:
        r1 = await session.click(ref="d1", quick_snapshot=False)
        assert r1.ok
        # Cursor jumped from (100, 100) to (450, 300) via our click; next step must NOT trip.
        r2 = await session.type_into("hello", ref="d2", quick_snapshot=False)
        assert r2.ok

        # Now simulate the user manually moving the mouse 120px away.
        pos[0] += 120
        r3 = await session.click(ref="d1", quick_snapshot=False)
        assert not r3.ok
        assert r3.data.get("code") == YOUR_TURN
        assert r3.data.get("wall") == "hands"
        assert is_paused()
    finally:
        set_paused(False)


@pytest.mark.asyncio
async def test_desktop_open_event_driven_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[float] = []
    hwnds = iter([100, 100, 200])

    async def fake_wait(s: float) -> None:
        waits.append(s)

    monkeypatch.setattr("arelis.desktop.session.sys.platform", "win32")
    monkeypatch.setattr("arelis.desktop.session.cooperative_wait", fake_wait)
    monkeypatch.setattr("arelis.desktop.session.foreground_hwnd", lambda: next(hwnds, 200))
    monkeypatch.setattr("arelis.desktop.session.match_window", lambda _t: None)
    monkeypatch.setattr("arelis.desktop.session.uia_available", lambda: False)

    session = DesktopSession()

    # 1. Existing window focused -> single 0.05s settle
    monkeypatch.setattr(
        "arelis.desktop.session.open_app",
        lambda _t, aliases=None: ("Focused Spotify.", None),
    )
    res_focus = await session.open("spotify")
    assert res_focus.ok
    assert waits == [0.05]

    # 2. Cold launch -> polls until foreground_hwnd changes from 100 to 200
    waits.clear()
    hwnds2 = iter([100, 100, 200])
    monkeypatch.setattr("arelis.desktop.session.foreground_hwnd", lambda: next(hwnds2, 200))
    monkeypatch.setattr(
        "arelis.desktop.session.open_app",
        lambda _t, aliases=None: ("Opened Calculator.", None),
    )
    res_open = await session.open("calc")
    assert res_open.ok
    assert waits == [0.08, 0.08]


@pytest.mark.asyncio
async def test_desktop_tool_batch_and_policy_gates() -> None:
    session = DesktopSession()
    quick_flags: list[bool] = []

    async def fake_open(target: str, *, quick_snapshot: bool = True) -> DeskResult:
        quick_flags.append(quick_snapshot)
        return DeskResult(ok=True, output=f"Opened {target}.", data={"target": target})

    async def fake_type_into(
        text: str, *, into: str = "", ref: str = "", clear: bool = False, quick_snapshot: bool = True
    ) -> DeskResult:
        quick_flags.append(quick_snapshot)
        return DeskResult(ok=True, output=f"Typed {text}.", data={"label": into or ref})

    async def fake_click(**kwargs: object) -> DeskResult:
        if kwargs.get("text") == "Delete":
            return DeskResult(
                ok=False,
                output="Your turn: delete",
                data={"code": YOUR_TURN, "wall": "delete"},
            )
        return DeskResult(ok=True, output="Clicked.", data={"label": kwargs.get("text")})

    session.open = fake_open  # type: ignore[method-assign]
    session.type_into = fake_type_into  # type: ignore[method-assign]
    session.click = fake_click  # type: ignore[method-assign]
    tool = DesktopTool(session)

    res = await tool.run(
        action="batch",
        steps=[
            {"action": "open", "target": "notepad"},
            {"action": "type", "text": "hello world"},
        ],
    )
    assert res.ok
    assert res.data.get("steps_run") == 2
    assert "Opened notepad." in res.output and "Typed hello world." in res.output
    # Intermediate step skipped quick snapshot; final step took it.
    assert quick_flags == [False, True]

    # Batch stops immediately on wall
    stopped = await tool.run(
        action="batch",
        steps=[
            {"action": "open", "target": "notepad"},
            {"action": "click", "text": "Delete"},
            {"action": "type", "text": "never"},
        ],
    )
    assert not stopped.ok
    assert stopped.data.get("code") == YOUR_TURN
    assert stopped.data.get("steps_run") == 2

    # Policy inspects steps inside batch
    batch_with_delete = {
        "action": "batch",
        "steps": [
            {"action": "open", "target": "explorer"},
            {"action": "click", "text": "Delete"},
        ],
    }
    assert action_is_destructive("desktop", batch_with_delete)
    assert always_pause("desktop", batch_with_delete)
    set_confirm_mode("card")
    assert evaluate_confirm("desktop", batch_with_delete, asked=True, risk="side_effect")


def test_installed_apps_discovery_and_filtering() -> None:
    sample_list = (
        '[{"Name":"Spotify","AppID":"SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify"},'
        '{"Name":"Command Prompt","AppID":"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\\\cmd.exe"},'
        '{"Name":"Windows PowerShell","AppID":"Microsoft.Windows.PowerShell"},'
        '{"Name":"Blender 4.2","AppID":"BlenderFoundation.Blender"}]'
    )
    parsed = apps_mod._parse_start_apps_json(sample_list)
    assert "spotify" in parsed
    assert "blender 4.2" in parsed
    assert "command prompt" not in parsed
    assert "windows powershell" not in parsed

    single = apps_mod._parse_start_apps_json('{"Name":"Obsidian","AppID":"Obsidian.App"}')
    assert single == {"obsidian": ("Obsidian", "Obsidian.App")}

    assert apps_mod.find_installed_app("blender", apps=parsed) == (
        "Blender 4.2",
        "BlenderFoundation.Blender",
    )
    assert apps_mod.find_installed_app("blender4.2", apps=parsed) == (
        "Blender 4.2",
        "BlenderFoundation.Blender",
    )


def test_ocr_tsv_parsing_phrase_match_and_scaling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tsv = "\n".join(
        [
            "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext",
            "5\t1\t1\t1\t1\t1\t10\t20\t40\t16\t95\tPlay",
            "5\t1\t1\t1\t1\t2\t55\t20\t50\t16\t92\tLiked",
            "5\t1\t1\t1\t1\t3\t110\t20\t60\t16\t90\tSongs",
            "5\t1\t1\t1\t2\t1\t10\t60\t40\t16\t88\tPlay",
            "5\t1\t1\t1\t3\t1\t10\t90\t30\t16\t-1\t",
        ]
    )
    boxes = parse_tsv_boxes(tsv)
    assert len(boxes) == 4
    assert isinstance(boxes[0], OcrBox)

    hit_phrase = match_ocr_phrase(boxes, "Liked Songs")
    assert hit_phrase is not None
    cx, cy, label = hit_phrase
    assert label == "Liked Songs"
    assert cx == pytest.approx((55 + 170) / 2.0)
    assert cy == pytest.approx(28.0)

    hit_nth2 = match_ocr_phrase(boxes, "Play", nth=2)
    assert hit_nth2 is not None
    assert hit_nth2[1] == pytest.approx(68.0)

    from PIL import Image

    img_path = tmp_path / "win.png"
    Image.new("RGB", (200, 100), color="black").save(img_path)
    monkeypatch.setattr("arelis.desktop.ocr_click.tesseract_available", lambda: True)
    monkeypatch.setattr("arelis.desktop.ocr_click._run_tsv", lambda _p: tsv)

    # Window is 400x200 at (1000, 500) -> 2x scale relative to 200x100 image
    scaled = find_text_in_image(img_path, (1000, 500, 1400, 700), "Liked Songs")
    assert scaled is not None
    sx, sy, s_label = scaled
    assert s_label == "Liked Songs"
    assert sx == pytest.approx(1000 + cx * 2.0)
    assert sy == pytest.approx(500 + cy * 2.0)


@pytest.mark.asyncio
async def test_desktop_session_ocr_click_fallback_and_wall_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = DesktopSession()
    monkeypatch.setattr(session, "_hands", lambda: None)
    monkeypatch.setattr("arelis.desktop.session.foreground_title", lambda: "Spotify")
    clicked: list[tuple[float, float]] = []

    async def fake_snap() -> DeskResult:
        return DeskResult(ok=True, output="[d1] button 'Close'")

    async def fake_click_xy(x: float, y: float) -> None:
        clicked.append((x, y))

    monkeypatch.setattr(session, "snapshot", fake_snap)
    monkeypatch.setattr("arelis.desktop.session.click_xy", fake_click_xy)

    async def fake_ocr_fallback(text: str, *, nth: int = 0) -> tuple[float, float, str] | None:
        del nth
        if text == "Liked Songs":
            return (320.0, 240.0, "Liked Songs")
        if text == "Pay now":
            return (400.0, 500.0, "Pay now")
        return None

    monkeypatch.setattr(session, "_ocr_click_fallback", fake_ocr_fallback)

    ok_res = await session.click(text="Liked Songs")
    assert ok_res.ok
    assert ok_res.data.get("via") == "ocr"
    assert clicked == [(320.0, 240.0)]

    # Wall check still protects OCR clicks
    set_paused(False)
    try:
        wall_res = await session.click(text="Pay now")
        assert not wall_res.ok
        assert wall_res.data.get("wall") == "pay"
        assert is_paused()
    finally:
        set_paused(False)


@pytest.mark.asyncio
async def test_desktop_tool_media_shortcuts_and_clipboard_paste(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = DesktopSession()
    session.press = AsyncMock(return_value=DeskResult(ok=True, output="Pressed."))  # type: ignore[method-assign]
    session.hotkey = AsyncMock(return_value=DeskResult(ok=True, output="Pressed."))  # type: ignore[method-assign]
    tool = DesktopTool(session)

    await tool.run(action="play_pause")
    session.press.assert_awaited_with("playpause")
    await tool.run(action="volume_up")
    session.press.assert_awaited_with("volumeup")
    await tool.run(action="select_all")
    session.hotkey.assert_awaited_with("ctrl+a")
    await tool.run(action="copy")
    session.hotkey.assert_awaited_with("ctrl+c")

    pasted: list[str] = []

    async def fake_paste(txt: str) -> bool:
        pasted.append(txt)
        return True

    monkeypatch.setattr(input_mod, "sys", types.SimpleNamespace(platform="win32"))
    monkeypatch.setattr(input_mod, "paste_text_via_clipboard", fake_paste)
    monkeypatch.setattr(input_mod, "cooperative_wait", AsyncMock())
    await input_mod.type_text("A" * 150)
    assert pasted == ["A" * 150]


def test_voice_desktop_detection_and_drive_round_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for phrase in (
        "pause my music",
        "skip the track",
        "turn up the volume",
        "mute the audio",
        "switch to Chrome",
        "minimize Firefox",
    ):
        assert user_asked_for_desktop(phrase), phrase

    for neg in ("open youtube", "open chrome", "pause", "pause the simulation", "Pay now"):
        assert not user_asked_for_desktop(neg), neg

    monkeypatch.setattr(
        "arelis.desktop.apps.is_known_installed_app",
        lambda name: name.lower() == "audacity",
    )
    assert user_asked_for_desktop("open Audacity")
    assert not user_asked_for_desktop("open nonexistentappxyz")

    assert turn_round_budget("fast", "open notepad", {"drive_max_rounds": 16}, 8) == 16
    assert turn_round_budget("fast", "open youtube", {"drive_max_rounds": 16}, 8) == 16
    assert turn_round_budget("fast", "hello there", {"drive_max_rounds": 16}, 8) == 8


@pytest.mark.asyncio
async def test_media_keys_skip_hands_and_reset_clears_stale_pause(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import arelis.desktop.session as sess_mod
    from arelis.browser.hold import is_paused, set_paused

    monkeypatch.setattr(sess_mod, "sys", types.SimpleNamespace(platform="win32"))
    pos = (10, 10)
    monkeypatch.setattr(sess_mod, "cursor_pos", lambda: pos)
    monkeypatch.setattr(sess_mod, "mouse_moved_since", lambda origin: origin != pos)
    monkeypatch.setattr(sess_mod, "press_key", AsyncMock(return_value=""))

    session = DesktopSession()
    session._hands_origin = (0, 0)
    # Moving the mouse would trip _hands() on a regular key, NOT on a media key.
    pos = (250, 250)
    res_media = await session.press("playpause")
    assert res_media.ok

    # reset_hands clears stale cursor origin so a subsequent press succeeds.
    set_paused(True)
    session.reset_hands()
    set_paused(False)
    res_enter = await session.press("enter")
    assert res_enter.ok
    assert not is_paused()


def test_dark_mode_ocr_fallback_inverts_and_scales_coords(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PIL import Image, ImageDraw

    from arelis.desktop.ocr_click import find_text_in_image

    dark_img = tmp_path / "dark_calc.png"
    im = Image.new("RGB", (200, 100), color=(32, 32, 32))
    draw = ImageDraw.Draw(im)
    draw.text((20, 20), "Scientific", fill=(245, 245, 245))
    im.save(dark_img)

    monkeypatch.setattr("arelis.desktop.ocr_click.tesseract_available", lambda: True)
    tsv_proc = "\n".join(
        [
            "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext",
            "5\t1\t1\t1\t1\t1\t40\t40\t120\t30\t95\tScientific",
        ]
    )

    def fake_run_tsv(path: Path, psm: str = "11") -> str:
        # Raw path misses dark text; preprocessed 2x inverted image finds it
        if Path(path) == dark_img:
            return ""
        if psm == "11":
            return tsv_proc
        return ""

    monkeypatch.setattr("arelis.desktop.ocr_click._run_tsv", fake_run_tsv)
    hit = find_text_in_image(dark_img, (100, 200, 300, 300), "Scientific")
    assert hit is not None
    x, y, label = hit
    assert label == "Scientific"
    # Preprocessed image is 400x200 -> center (100, 55) in 400x200 maps to (50, 27.5) in 200x100
    assert x == pytest.approx(150.0)
    assert y == pytest.approx(227.5)


def test_grab_window_uses_region_fallback_when_qt_capture_is_blank(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PIL import Image

    from arelis.desktop import pixels

    blank_png = tmp_path / "blank.png"
    bright_png = tmp_path / "bright.png"
    Image.new("RGB", (64, 64), color=(0, 0, 0)).save(blank_png)
    Image.new("RGB", (64, 64), color=(210, 210, 210)).save(bright_png)
    assert pixels._is_blank_png(blank_png)
    assert not pixels._is_blank_png(bright_png)

    out_path = tmp_path / "out.png"

    class _FakeScreen:
        def grabWindow(self, _hwnd: int) -> object:
            return object()

    def fake_save(_pix: object, dest: Path | None, *, empty: str = "") -> Path:
        del empty
        target = dest or out_path
        Image.new("RGB", (64, 64), color=(0, 0, 0)).save(target)
        return target

    called: list[int] = []

    def fake_region(hwnd: int, dest: Path) -> Path:
        called.append(hwnd)
        Image.new("RGB", (64, 64), color=(180, 180, 180)).save(dest)
        return dest

    monkeypatch.setattr(
        pixels,
        "list_screens",
        lambda: [pixels.DeskScreen(1, "Screen", 0, 0, 1920, 1080, True, _FakeScreen())],
    )
    monkeypatch.setattr(pixels, "_save_pix", fake_save)
    monkeypatch.setattr(pixels, "_grab_hwnd_region", fake_region)

    res = pixels.grab_window(4242, dest=out_path)
    assert res == out_path
    assert called == [4242]
    assert not pixels._is_blank_png(out_path)
