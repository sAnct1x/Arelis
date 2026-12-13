"""Page actions + fake driver for offline tests (re-export facade)."""

from __future__ import annotations

import asyncio as asyncio
import time as time

from arelis.browser.driver_types import (
    _CDP_CONNECT_BACKOFF_CAP_S as _CDP_CONNECT_BACKOFF_CAP_S,
)
from arelis.browser.driver_types import (
    _CDP_CONNECT_BACKOFF_S as _CDP_CONNECT_BACKOFF_S,
)
from arelis.browser.driver_types import (
    _CDP_CONNECT_BUDGET_S as _CDP_CONNECT_BUDGET_S,
)
from arelis.browser.driver_types import (
    _CDP_DEAD_TIPS as _CDP_DEAD_TIPS,
)
from arelis.browser.driver_types import (
    _PRESS_KEYS as _PRESS_KEYS,
)
from arelis.browser.driver_types import (
    _PRESS_MODIFIERS as _PRESS_MODIFIERS,
)
from arelis.browser.driver_types import (
    _SECRET_AUTOCOMPLETE as _SECRET_AUTOCOMPLETE,
)
from arelis.browser.driver_types import (
    _SECRET_INPUT_TYPES as _SECRET_INPUT_TYPES,
)
from arelis.browser.driver_types import (
    CLICK_TIMEOUT_MS as CLICK_TIMEOUT_MS,
)
from arelis.browser.driver_types import (
    GLOW_S as GLOW_S,
)
from arelis.browser.driver_types import (
    NAV_TIMEOUT_MS as NAV_TIMEOUT_MS,
)
from arelis.browser.driver_types import (
    SETTLE_POLL_S as SETTLE_POLL_S,
)
from arelis.browser.driver_types import (
    SETTLE_S as SETTLE_S,
)
from arelis.browser.driver_types import (
    ActionResult as ActionResult,
)
from arelis.browser.driver_types import (
    BrowserDriver as BrowserDriver,
)
from arelis.browser.driver_types import (
    ElementInfo as ElementInfo,
)
from arelis.browser.driver_types import (
    _ensure_parent_dir as _ensure_parent_dir,
)
from arelis.browser.driver_types import (
    _file_size_sync as _file_size_sync,
)
from arelis.browser.driver_types import (
    _is_cdp_dead as _is_cdp_dead,
)
from arelis.browser.driver_types import (
    _playwright_fail as _playwright_fail,
)
from arelis.browser.driver_types import (
    _same_open_url as _same_open_url,
)
from arelis.browser.driver_types import (
    _write_bytes_sync as _write_bytes_sync,
)
from arelis.browser.driver_types import (
    compact_visible_text as compact_visible_text,
)
from arelis.browser.driver_types import (
    format_tab_read as format_tab_read,
)
from arelis.browser.driver_types import (
    normalize_press_key as normalize_press_key,
)
from arelis.browser.fake_driver import (
    _FAKE_PNG as _FAKE_PNG,
)
from arelis.browser.fake_driver import (
    FakeDriver as FakeDriver,
)
from arelis.browser.playwright_driver import PlaywrightDriver as PlaywrightDriver
from arelis.browser.playwright_js import (
    SETTLE_HAS_RESULT_JS as SETTLE_HAS_RESULT_JS,
)
from arelis.browser.playwright_js import (
    _glow_ref as _glow_ref,
)
from arelis.browser.playwright_js import (
    _glow_xy as _glow_xy,
)
from arelis.browser.playwright_js import (
    _page_heading as _page_heading,
)
