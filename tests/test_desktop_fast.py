"""Tests for accelerated Win32 UIA snapshot caching and media/volume virtual keys."""

from __future__ import annotations

import sys
import types

import arelis.desktop.snapshot as snapshot
from arelis.desktop.input import parse_key


class _Rect:
    def __init__(self, left: float, top: float, width: float, height: float) -> None:
        self.left = left
        self.top = top
        self.right = left + width
        self.bottom = top + height


class _FakeCachedEl:
    def __init__(
        self,
        *,
        name: str = "",
        auto_id: str = "",
        ctype: int = 50000,
        rect: _Rect | tuple[float, float, float, float] | None = None,
        is_password: bool = False,
        value: str = "",
        toggle: int | None = None,
    ) -> None:
        self.CachedName = name
        self.CachedAutomationId = auto_id
        self.CachedControlType = ctype
        self.CachedBoundingRectangle = rect or _Rect(10, 20, 100, 40)
        self.CachedIsPassword = is_password
        self._value = value
        self._toggle = toggle
        self.value_queries = 0
        self.toggle_queries = 0

    def GetCurrentPropertyValue(self, pid: int) -> object:
        if pid == snapshot.UIA_VALUE_VALUE_PROPERTY_ID:
            self.value_queries += 1
            return self._value
        if pid == snapshot.UIA_TOGGLE_STATE_PROPERTY_ID:
            self.toggle_queries += 1
            if self._toggle is None:
                raise RuntimeError("no toggle")
            return self._toggle
        raise KeyError(pid)


class _FakeLegacyEl:
    def __init__(self, props: dict[int, object]) -> None:
        self._props = props

    def GetCurrentPropertyValue(self, pid: int) -> object:
        if pid not in self._props:
            raise KeyError(pid)
        return self._props[pid]


class _FakeFound:
    def __init__(self, items: list[object]) -> None:
        self._items = items
        self.Length = len(items)

    def GetElement(self, idx: int) -> object:
        return self._items[idx]


def _ensure_uia_constants(monkeypatch) -> dict[str, int]:
    ids = {
        "TreeScope_Descendants": 4,
        "UIA_AutomationIdPropertyId": 30011,
        "UIA_BoundingRectanglePropertyId": 30001,
        "UIA_ControlTypePropertyId": 30003,
        "UIA_IsOffscreenPropertyId": 30022,
        "UIA_IsPasswordPropertyId": 30019,
        "UIA_NamePropertyId": 30005,
    }
    mod = types.ModuleType("comtypes.gen.UIAutomationClient")
    for k, v in ids.items():
        setattr(mod, k, v)
    comtypes_mod = types.ModuleType("comtypes")
    gen_mod = types.ModuleType("comtypes.gen")
    monkeypatch.setitem(sys.modules, "comtypes", comtypes_mod)
    monkeypatch.setitem(sys.modules, "comtypes.gen", gen_mod)
    monkeypatch.setitem(sys.modules, "comtypes.gen.UIAutomationClient", mod)
    return ids


def test_parse_key_media_volume_and_navigation() -> None:
    expected = {
        "mute": 0xAD,
        "volumemute": 0xAD,
        "voldown": 0xAE,
        "volumedown": 0xAE,
        "volup": 0xAF,
        "volumeup": 0xAF,
        "medianext": 0xB0,
        "nexttrack": 0xB0,
        "mediaprev": 0xB1,
        "prevtrack": 0xB1,
        "mediastop": 0xB2,
        "mediaplaypause": 0xB3,
        "playpause": 0xB3,
        "printscreen": 0x2C,
        "prtsc": 0x2C,
        "insert": 0x2D,
        "ins": 0x2D,
    }
    for key, code in expected.items():
        assert parse_key(key) == code


def test_walk_uia_uses_cache_request_and_filters_value_toggle_queries(monkeypatch) -> None:
    _ensure_uia_constants(monkeypatch)

    btn = _FakeCachedEl(name="Play", ctype=50000, value="ignored-on-btn")
    pwd = _FakeCachedEl(
        auto_id="pwd_box", ctype=50004, is_password=True, value="secret123"
    )
    edit = _FakeCachedEl(name="Search", ctype=50004, value="quantum field theory")
    chk = _FakeCachedEl(name="Muted", ctype=50002, toggle=1)
    empty = _FakeCachedEl(name="", auto_id="", ctype=50000)

    class _CacheReq:
        def __init__(self) -> None:
            self.props: list[int] = []

        def AddProperty(self, pid: int) -> None:
            self.props.append(pid)

    class _Root:
        def __init__(self) -> None:
            self.used_cache = False

        def FindAllBuildCache(self, scope: int, cond: object, cr: object) -> _FakeFound:
            assert scope == 4
            assert cond == ("prop", 30022, False)
            assert len(cr.props) == 5  # type: ignore[attr-defined]
            self.used_cache = True
            return _FakeFound([empty, btn, pwd, edit, chk])

    class _Uia:
        def CreateCacheRequest(self) -> _CacheReq:
            return _CacheReq()

        def CreatePropertyCondition(self, pid: int, val: object) -> tuple[str, int, object]:
            return ("prop", pid, val)

    root = _Root()
    uia = _Uia()
    monkeypatch.setattr(snapshot, "_uia_client", lambda: uia)
    monkeypatch.setattr(snapshot, "_foreground_root", lambda _u: root)
    snapshot._UIA_LOCAL.__dict__.pop("cache_bundle", None)

    refs = snapshot._walk_uia(limit=10)
    assert root.used_cache
    assert [r.name for r in refs] == ["Play", "pwd_box", "Search", "Muted"]
    assert refs[0].value == ""
    assert btn.value_queries == 0  # skipped Value IPC for plain buttons
    assert pwd.value_queries == 0  # skipped Value IPC on password inputs
    assert refs[1].is_password and refs[1].value == ""
    assert refs[2].value == "quantum field theory"
    assert refs[3].state == "checked"


def test_walk_uia_falls_back_cleanly_without_build_cache(monkeypatch) -> None:
    ids = _ensure_uia_constants(monkeypatch)

    el_offscreen = _FakeLegacyEl({ids["UIA_IsOffscreenPropertyId"]: True})
    el_btn = _FakeLegacyEl(
        {
            ids["UIA_IsOffscreenPropertyId"]: False,
            ids["UIA_NamePropertyId"]: "Submit",
            ids["UIA_ControlTypePropertyId"]: 50000,
            ids["UIA_BoundingRectanglePropertyId"]: (0, 0, 80, 30),
            ids["UIA_IsPasswordPropertyId"]: False,
        }
    )

    class _LegacyRoot:
        def FindAll(self, scope: int, cond: object) -> _FakeFound:
            assert scope == 4
            assert cond == "TRUE"
            return _FakeFound([el_offscreen, el_btn])

    class _LegacyUia:
        def CreateTrueCondition(self) -> str:
            return "TRUE"

    monkeypatch.setattr(snapshot, "_uia_client", lambda: _LegacyUia())
    monkeypatch.setattr(snapshot, "_foreground_root", lambda _u: _LegacyRoot())

    refs = snapshot._walk_uia(limit=5)
    assert len(refs) == 1
    assert refs[0].name == "Submit"
    assert refs[0].role == "button"
