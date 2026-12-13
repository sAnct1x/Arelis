from __future__ import annotations

from arelis.ui.theme_qss_chat import chat_composer_qss, controls_qss
from arelis.ui.theme_qss_chrome import chrome_base_qss, chrome_status_qss, dock_tab_bar_qss
from arelis.ui.theme_qss_panels import panels_qss
from arelis.ui.theme_qss_settings import dialogs_qss, settings_qss

__all__ = ["dock_tab_bar_qss", "stylesheet"]


def stylesheet() -> str:
    return "".join(
        [
            chrome_base_qss(),
            settings_qss(),
            chrome_status_qss(),
            panels_qss(),
            chat_composer_qss(),
            controls_qss(),
            dialogs_qss(),
        ]
    )
