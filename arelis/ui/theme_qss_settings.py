from __future__ import annotations

from arelis.ui.theme_tokens import (
    COLORS,
    FONT_PX,
    GLASS,
    SPACE,
    TYPE,
    control_pad_y,
)


def settings_qss() -> str:
    c = COLORS
    t = TYPE
    s = SPACE
    pad_y = control_pad_y()
    return f"""    #SettingsDialog, #ContactsInbox, #NotificationsInbox, #SmsChat,
    #GlassDialog, #CalendarWindow {{
        background: {c['plate']};
        border: none;
        color: {c['text']};
    }}
    #SettingsHeading {{
        color: {c['accent2']};
        font-size: 15px;
        font-weight: 400;
        letter-spacing: {t['track_heading']};
        background: transparent;
        padding: {s['hair']}px 0;
    }}
    #SettingsClose, #SettingsMinimize {{
        background: transparent;
        border: 1px solid {c['edge_soft']};
        border-radius: 8px;
        color: {c['text_dim']};
        font-size: 12px;
    }}
    /* Close is the only chrome button that turns red. Minimize puts the window
       away and is undone by clicking the tray; it does not deserve the same
       alarm, and wearing #SettingsClose is how the SMS tile came to have one. */
    #SettingsClose:hover {{
        background: {c['danger_fill']};
        border-color: {c['danger_edge']};
        color: {c['status_white']};
    }}
    #SettingsMinimize:hover {{
        background: {c['hover']};
        border-color: {c['accent']};
        color: {c['accent']};
    }}
    #SettingsHint, #SettingsNotifyUrl {{
        color: {c['accent2']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        background: transparent;
    }}
    #SettingsHint {{
        color: {c['hint']};
    }}
    #SettingsNotifyUrl {{
        color: {c['text']};
        padding: {s['inset']}px {s['inset']}px;
        background: {c['well_soft']};
        border: 1px solid {c['edge_warm']};
        border-radius: 10px;
        margin-top: {s['gap']}px;
    }}
    /* No radius and no padding. A frame here shrinks the contents rect
       under the pixmap, the code draws past the label, and the URL row
       paints over the quiet zone. */
    #SettingsPairQr, #SettingsInstallQr {{
        background: {c['text']};
        border: none;
        border-radius: 0;
        padding: 0;
        margin: 0;
    }}
    #SettingsNotifyScroll, #SettingsNotifyViewport,
    #SettingsWindowScroll, #SettingsWindowViewport {{
        background: {c['panel_fill']};
        border: none;
    }}
    #SettingsDisclosure {{
        color: {c['hint']};
        background: transparent;
        border: none;
        padding: 2px 0;
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
    }}
    #SettingsDisclosure:hover {{
        color: {c['accent2']};
        background: transparent;
    }}
    #SettingsSection {{
        color: {c['accent2']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        background: transparent;
        padding-top: {pad_y}px;
    }}
    #SettingsFieldLabel {{
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        background: transparent;
        padding-right: {s['gap']}px;
    }}
    #SettingsTabs {{
        background: transparent;
        border: none;
    }}
    #SettingsTabs::pane {{
        border: 1px solid {c['edge_strong']};
        border-radius: {int(GLASS['radius'])}px;
        background: {c['panel_fill']};
        top: 8px;
        padding: {s['gap']}px;
    }}
    #SettingsTabBody {{
        background: {c['panel_fill']};
        border: none;
    }}
    #SettingsTabs QTabBar {{
        background: transparent;
    }}
    #SettingsTabs QTabBar::tab {{
        background-color: {c['raised']};
        border: 1px solid {c['edge']};
        border-radius: 8px;
        color: {c['text_dim']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        padding: {pad_y}px {s['plate']}px;
        margin-right: 6px;
        min-width: 52px;
    }}
    #SettingsTabs QTabBar::tab:hover {{
        color: {c['accent']};
        border-color: {c['edge_strong']};
        background: {c['hover']};
    }}
    #SettingsTabs QTabBar::tab:selected {{
        color: {c['accent2']};
        border-color: {c['edge_hot']};
        background: {c['tab_selected']};
    }}
    #SettingsField {{
        min-width: 180px;
    }}
    #SettingsList {{
        background-color: {c['well']};
        border: 1px solid {c['edge']};
        border-radius: 8px;
        color: {c['text']};
        outline: none;
        padding: {s['micro']}px;
    }}
    #SettingsList::item {{
        color: {c['text']};
        padding: {pad_y}px {s['gap']}px;
        border-radius: 6px;
    }}
    #SettingsList::item:selected {{
        background-color: {c['tab_selected']};
        color: {c['accent2']};
    }}
    #SettingsList::item:hover {{
        background-color: {c['hover_strong']};
        color: {c['accent']};
    }}
    #SettingsSlider::groove:horizontal {{
        height: 6px;
        border-radius: 3px;
        background: {c['groove']};
        border: 1px solid {c['edge']};
    }}
    #SettingsSlider::handle:horizontal {{
        width: 14px;
        height: 14px;
        margin: -5px 0;
        border-radius: 7px;
        background: {c['accent']};
        border: 1px solid {c['edge_bright']};
    }}
    #SettingsButtons QPushButton {{
        min-width: 72px;
        padding: {pad_y}px {s['plate']}px;
        background-color: {c['raised']};
        color: {c['text']};
        border: 1px solid {c['edge_strong']};
    }}
    #SettingsTabBody QPushButton {{
        background-color: {c['raised']};
        color: {c['text']};
        border: 1px solid {c['edge']};
    }}
    QCheckBox {{
        color: {c['text']};
        spacing: 8px;
        background: transparent;
    }}
    QCheckBox::indicator {{
        width: 15px;
        height: 15px;
        border-radius: 4px;
        border: 1px solid {c['edge_mid']};
        background: {c['inset']};
    }}
    QCheckBox::indicator:checked {{
        background: {c['accent']};
        border-color: {c['accent']};
    }}
"""


def dialogs_qss() -> str:
    c = COLORS
    t = TYPE
    s = SPACE
    pad_y = control_pad_y()
    return f"""    /* Frameless in-app dialogs: first run, confirms, the update prompt. */
    #DialogHeading, #GlassDialogHeading {{
        color: {c['accent2']};
        font-size: 15px;
        font-weight: 400;
        letter-spacing: {t['track_heading']};
        background: transparent;
        padding: {s['hair']}px 0;
    }}
    #DialogBody {{
        color: {c['text']};
        font-size: {FONT_PX}px;
        background: transparent;
    }}
    #DialogNote {{
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        background: transparent;
    }}
    #DialogWarning {{
        color: {c['danger']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        background: transparent;
    }}
    #DialogPath {{
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        background: {c['well_soft']};
        border: 1px solid {c['edge_warm']};
        border-radius: 8px;
        padding: {s['inset']}px {s['inset']}px;
    }}
    #DialogProgress {{
        background: {c['inset']};
        border: 1px solid {c['edge']};
        border-radius: 6px;
        height: 10px;
        text-align: center;
        color: transparent;
    }}
    #DialogProgress::chunk {{
        background: {c['accent']};
        border-radius: 5px;
    }}
    #SetupChoice {{
        color: {c['text']};
        font-size: {FONT_PX}px;
        spacing: 10px;
        padding: {s['micro']}px 0;
        background: transparent;
    }}
    #SetupChoice::indicator {{
        width: 14px;
        height: 14px;
        border-radius: 7px;
        border: 1px solid {c['edge_mid']};
        background: {c['inset']};
    }}
    #SetupChoice::indicator:checked {{
        background: {c['accent']};
        border-color: {c['edge_hot']};
    }}
    #DialogButton, #DialogPrimary {{
        background: {c['button_fill']};
        color: {c['text']};
        border: 1px solid {c['edge']};
        border-radius: 8px;
        padding: {pad_y}px {s['plate']}px;
        font-size: {FONT_PX}px;
    }}
    #DialogButton:hover, #DialogPrimary:hover {{
        background: {c['button_hover']};
        border-color: {c['edge_mid']};
    }}
    #DialogPrimary {{
        background: {c['raised_warm']};
        color: {c['accent2']};
        border-color: {c['edge_strong']};
    }}
    #DialogPrimary:hover {{
        background: {c['button_hover_hot']};
        border-color: {c['edge_hot']};
    }}
    /* The destroying answer is the one that has to look like it. Colour is the
       only warning left once the safe answer holds focus. */
    #DialogButton[tone="danger"] {{
        background: {c['danger_fill_soft']};
        color: {c['danger']};
        border-color: {c['danger_edge_soft']};
    }}
    #DialogButton[tone="danger"]:hover {{
        background: {c['danger_fill']};
        border-color: {c['danger_edge']};
    }}
    #DialogButton:focus, #DialogPrimary:focus {{
        border-color: {c['edge_hot']};
    }}
    """
