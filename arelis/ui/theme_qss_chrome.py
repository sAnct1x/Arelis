from __future__ import annotations

from arelis.ui.theme_tokens import (
    COLORS,
    FONT_PX,
    METRICS,
    SPACE,
    TYPE,
    control_pad_y,
)


def dock_tab_bar_qss() -> str:
    """Opaque ember tabs. Translucent QSS on a Windows QTabBar shows grey through."""
    c = COLORS
    t = TYPE
    s = SPACE
    pad_y = control_pad_y()
    return f"""
    QTabBar {{
        background: transparent;
    }}
    QTabBar::tab {{
        background-color: {c['raised']};
        color: {c['text_dim']};
        border: 1px solid {c['edge']};
        border-radius: 8px;
        padding: {pad_y}px {s['plate']}px;
        margin-right: {s['micro']}px;
        min-width: 52px;
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        letter-spacing: {TYPE['track_mid']};
    }}
    QTabBar::tab:selected {{
        color: {c['accent2']};
        background-color: {c['tab_selected']};
        border-color: {c['edge_hot']};
    }}
    QTabBar::tab:hover {{
        color: {c['accent']};
        background-color: {c['hover_strong']};
        border-color: {c['edge_strong']};
    }}
    """


def chrome_base_qss() -> str:
    c = COLORS
    t = TYPE
    s = SPACE
    return f"""
    QMainWindow {{
        background: transparent;
        color: {c['text']};
        font-size: {FONT_PX}px;
    }}
    #StageRoot {{
        background: transparent;
        color: {c['text']};
        font-size: {FONT_PX}px;
    }}
    QWidget {{
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
    }}
    /* Glass panels: painted in code — keep stylesheets transparent */
    #GlassPanel, #GlassDockContent, #ChatStage, #ChatPanelInner, #ComposerInner,
    #FilamentChatGlass, #FilamentChatBody,
    #SettingsGlass, #NotifyInboxGlass, #CalendarWindowGlass, #NotifyCard,
    #DriveStrip, #ChatEmpty, #VoidPromptHost,
    #VoidVoiceHost, #GlassDialogGlass {{
        background: transparent;
        border: none;
    }}
    #TitleBar {{
        background-color: {c['veil']};
        border-bottom: 1px solid {c['hairline_faint']};
    }}
    #ChromeCaption {{
        background: transparent;
        border: none;
    }}
    #FloatingTitleBar {{
        background: transparent;
        border: none;
    }}
    #FloatingDockTitle {{
        color: {c['text_dim']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        letter-spacing: {t['track_mid']};
        background: transparent;
        border: none;
        padding: 0;
        margin: 0;
    }}
    #ChromeTitle {{
        color: {c['dim']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        letter-spacing: {t['track_mid']};
        background: transparent;
        border: none;
        padding: 0 {s['gap']}px 0 0;
    }}
    #ChromeTitle:hover {{
        color: {c['accent']};
        background: transparent;
        border: none;
    }}
    #ChromeViewBtn, #ChromeRoomsBtn, #ChromeSettingsBtn {{
        background: transparent;
        border: none;
        border-radius: 6px;
        padding: {s['micro']}px {s['gap']}px;
        color: {c['text_dim']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
    }}
    #ChromeViewBtn:hover, #ChromeRoomsBtn:hover, #ChromeSettingsBtn:hover {{
        color: {c['accent']};
        background: {c['hover']};
    }}
    #ChromeSpanBtn, #ChromeHandsBtn {{
        background: transparent;
        border: none;
        border-radius: 6px;
        padding: {s['hair']}px {s['gap']}px;
        color: {c['text_dim']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        letter-spacing: {t['track_mid']};
    }}
    #ChromeSpanBtn:hover, #ChromeHandsBtn:hover {{
        color: {c['accent']};
        background: {c['hover']};
    }}
    #ChromeSpanBtn:checked, #ChromeHandsBtn:checked {{
        color: {c['accent']};
    }}
"""


def chrome_status_qss() -> str:
    c = COLORS
    m = METRICS
    t = TYPE
    s = SPACE
    return f"""    #ChromeMin, #ChromeMax, #ChromeClose {{
        background: transparent;
        border: 1px solid transparent;
        border-radius: 7px;
        color: {c['text_dim']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        padding: 0;
    }}
    #ChromeMin:hover, #ChromeMax:hover {{
        background: {c['hover']};
        border-color: {c['rim']};
    }}
    #ChromeClose:hover {{
        background: {c['danger_fill']};
        border-color: {c['danger_edge']};
    }}
    #ChromeMin:pressed, #ChromeMax:pressed {{
        background: {c['sunk_soft']};
    }}
    QToolBar#ChromeToolBar {{
        background: transparent;
        border: none;
        spacing: 0;
        padding: 0;
        margin: 0;
    }}
    #ChromeStack {{
        background: transparent;
        border: none;
    }}
    #ReadinessStrip {{
        background-color: transparent;
        border-bottom: 1px solid {c['hairline_faint']};
    }}
    /* Borderless by design, so these carry colour and nothing else. The
       status rules used to set border-color as well, on a rule that has
       declared `border: none` two lines above. */
    #ReadinessChip {{
        background-color: transparent;
        border: none;
        border-radius: 0;
        padding: 1px {s['gap']}px;
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        letter-spacing: {t['track_mid']};
    }}
    #ReadinessChip[status="ok"] {{
        color: {c['accent']};
    }}
    #ReadinessChip[status="info"] {{
        color: {c['text_dim']};
    }}
    #ReadinessChip[status="warn"] {{
        color: {c['warn']};
    }}
    #ReadinessChip[status="off"] {{
        color: {c['text_dim']};
    }}
    #ReadinessChip[status="wait"] {{
        color: {c['danger']};
        background-color: {c['danger_fill_soft']};
    }}
    #ReadinessChip[status="wait_dim"] {{
        color: {c['danger']};
        background-color: {c['danger_wash']};
    }}
    /* The notification count on the strip is a button, not a label: it opens
       the mailbox. It wore #ReadinessChip, a rule written for QLabels, so it
       had no pressed or hover state and no edge to aim at. */
    #ReadinessNotifyChip {{
        background-color: {c['chip']};
        border: 1px solid {c['edge_soft']};
        border-radius: 9px;
        padding: 1px {s['gap']}px;
        min-height: {m['row'] - 8}px;
        color: {c['warn']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        letter-spacing: {t['track_mid']};
    }}
    #ReadinessNotifyChip:hover {{
        background-color: {c['hover']};
        border-color: {c['accent']};
        color: {c['accent']};
    }}
    #ReadinessNotifyChip:pressed {{
        background-color: {c['sunk_soft']};
    }}
    #NotifyPill {{
        background-color: {c['chip_solid']};
        border: 1px solid {c['edge_mid']};
        border-radius: 10px;
        padding: {s['micro']}px {s['inset']}px;
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        letter-spacing: 0;
        min-height: {m['row']}px;
    }}
    #NotifyPill:hover {{
        border-color: {c['accent']};
        color: {c['status_white']};
    }}
    #NotifyCardTitle {{
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
    }}
    #NotifyCardBody {{
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
    }}
    /* Idle word is the body face. Tracking used to live here and in
       void_idle.py at once, and the measured width disagreed with the paint. */
    #VoidListenWord {{
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        letter-spacing: {t['track_idle']};
        background: transparent;
        border: none;
    }}
    /* Talk / dictate latched on the empty orbit: amber, not dim grey. */
    #VoidListenWord[live="true"] {{
        color: {c['accent']};
    }}
    #VoidListenWord[wake="true"] {{
        color: {c['accent']};
        font-size: 18px;
        font-weight: {t['body_weight']};
        letter-spacing: 0;
    }}
    #VoidGhostKey {{
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        letter-spacing: {t['track_wide']};
        background: transparent;
        border: none;
    }}
    #VoidGhostValue {{
        color: {c['text_soft']};
        font-size: {FONT_PX}px;
        background: transparent;
        border: none;
    }}
    #VoidReadoutKey {{
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        letter-spacing: 0;
        background: transparent;
        border: none;
    }}
    #VoidReadoutValue {{
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        letter-spacing: 0;
        background: transparent;
        border: none;
    }}
    #VoidHairline {{
        background: {c['hairline']};
    }}
    #ShortcutsSheet {{
        background-color: {c['bg1']};
    }}
    #ShortcutsTitle {{
        color: {c['text']};
        font-size: 18px;
        letter-spacing: 0;
        background: transparent;
    }}
    #ShortcutsGroup {{
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        letter-spacing: {t['track_wide']};
        background: transparent;
        padding-bottom: {s['micro']}px;
    }}
    #ShortcutsChord {{
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        background: transparent;
    }}
    #ShortcutsWhat {{
        color: {c['text_soft']};
        font-size: 12px;
        background: transparent;
    }}
    #ShortcutsAbout {{
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        background: transparent;
        padding-top: {s['inset']}px;
    }}
    #ReadinessSystems {{
        background-color: transparent;
        border: none;
        border-radius: 0;
        padding: 1px {s['gap']}px;
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        letter-spacing: {t['track_mid']};
    }}
    #ReadinessSystems:hover {{
        color: {c['accent']};
    }}
    #ReadinessSystems[status="ok"] {{
        color: {c['accent']};
    }}
    #ReadinessSystems[status="info"] {{
        color: {c['text_dim']};
    }}
    #ReadinessSystems[status="warn"] {{
        color: {c['warn']};
    }}
    #ReadinessSystems[status="off"] {{
        color: {c['text_dim']};
    }}
    #ReadinessSystems[status="wait"] {{
        color: {c['danger']};
        background-color: {c['danger_fill_soft']};
    }}
    #ReadinessSystems[status="wait_dim"] {{
        color: {c['danger']};
        background-color: {c['danger_wash']};
    }}
    /* A readout that drops down, not a menu. Every row is a fact about a
       subsystem and none of them is a command, so nothing here highlights on
       hover and nothing pretends to be pressable. The previous
       `::item:disabled {{ color: text }}` un-greyed the whole menu, which is
       exactly what made it read as nine dead buttons. */
    #ReadinessSystemsMenu {{
        background-color: {c['menu_fill']};
        border: 1px solid {c['edge']};
        border-radius: 10px;
        padding: {s['micro']}px;
        color: {c['text']};
        font-size: 12px;
    }}
    #ReadinessSystemsMenu::item {{
        padding: {s['micro']}px {s['gap']}px;
        border-radius: 0;
        background: transparent;
        color: {c['text_dim']};
    }}
    #ReadinessSystemsMenu::item:selected {{
        background: transparent;
        color: {c['text_dim']};
    }}
    #ReadinessSystemsMenu::item:disabled {{
        color: {c['text_dim']};
    }}
    #ReadinessSystemsCaption {{
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        letter-spacing: {t['track_idle']};
        background: transparent;
        padding: {s['micro']}px {s['gap']}px {s['hair']}px {s['gap']}px;
    }}
"""
