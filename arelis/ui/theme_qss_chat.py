from __future__ import annotations

from arelis.ui.theme_tokens import (
    COLORS,
    FONT_PX,
    FONTS,
    GLASS,
    METRICS,
    SPACE,
    TYPE,
    control_pad_y,
)


def chat_composer_qss() -> str:
    c = COLORS
    f = FONTS
    m = METRICS
    t = TYPE
    s = SPACE
    pad_y = control_pad_y()
    return f"""    QTextEdit, QPlainTextEdit {{
        background-color: transparent;
        border: none;
        border-radius: 10px;
        padding: {s['inset']}px;
        selection-background-color: {c['selection']};
    }}
    #ChatView {{
        background-color: transparent;
        border: none;
        padding: {s['inset']}px {s['stage']}px {s['plate']}px {s['plate']}px;
        font-size: 15px;
        font-weight: {t['body_weight']};
        color: {c['text']};
    }}
    #ThinkingView {{
        color: {c['thinking']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        background-color: transparent;
        border: none;
        padding: {s['micro']}px {s['hair']}px;
    }}
    #ThinkingFooter {{
        color: {c['dim']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        background: transparent;
        padding: 0 {s['hair']}px {s['micro']}px {s['hair']}px;
        border: none;
    }}
    #Editor {{
        font-family: {f['mono']};
        font-size: 12px;
        background-color: transparent;
        border: none;
        border-radius: 0;
        color: {c['text']};
        padding: {s['gap']}px {s['hair']}px;
    }}
    #OutputView {{
        font-family: {f['mono']};
        font-size: 12px;
        background-color: transparent;
        border: none;
        border-top: 1px solid {c['hairline_faint']};
        border-radius: 0;
        color: {c['text_dim']};
        padding: {pad_y}px {s['hair']}px;
    }}
    #WorkspaceImageWell {{
        border: 1px solid {c['hairline']};
        border-radius: 8px;
        color: {c['text_dim']};
        background: {c['inset']};
        padding: {s['micro']}px;
    }}
    #WorkspaceImageCaption {{
        color: {c['text_dim']};
        font-size: 12px;
        background: transparent;
        border: none;
        padding: 0;
    }}
    #WorkspaceImageStrip {{
        background: transparent;
        border: none;
    }}
    #WorkspaceImageStrip QScrollBar:horizontal {{
        background: transparent;
        height: 4px;
        margin: 0;
        border: none;
    }}
    #WorkspaceImageStrip QScrollBar::handle:horizontal {{
        background: {c['rim']};
        min-width: 24px;
        border-radius: 2px;
    }}
    #WorkspaceImageStrip QScrollBar::add-line:horizontal,
    #WorkspaceImageStrip QScrollBar::sub-line:horizontal {{
        width: 0;
        height: 0;
        background: transparent;
    }}
    #WorkspaceImageThumb {{
        border: 1px solid {c['hairline_faint']};
        border-radius: 6px;
        background: {c['sunk']};
        padding: 0;
    }}
    #WorkspaceImageThumb:hover {{
        border-color: {c['edge']};
        background: {c['hover_soft']};
    }}
    #WorkspaceImageThumb:checked {{
        border: 2px solid {c['edge_hot']};
        background: {c['sunk']};
    }}
    #ComposerInput {{
        background-color: transparent;
        border: none;
        padding: 4px {s['micro']}px;
        border-radius: 0;
        color: {c['text']};
        font-size: 16px;
        font-weight: {t['body_weight']};
        letter-spacing: 0;
        selection-background-color: {c['selection']};
    }}
    #ComposerInput:focus {{
        border: none;
    }}
    #ComposerInput::placeholder {{
        color: {c['text_muted']};
    }}
    #VoidIdlePlaceholder {{
        color: {c['text_muted']};
        font-size: 18px;
        font-weight: {t['body_weight']};
        letter-spacing: 0;
        background: transparent;
        border: none;
    }}
    #FilamentFloat {{
        background: transparent;
        border: 1px solid transparent;
        border-radius: 10px;
        color: rgba(238, 232, 255, 0.92);
        font-size: 15px;
        font-weight: 500;
        letter-spacing: {t['track_mid']};
        padding: 2px 8px;
    }}
    #FilamentFloat:hover {{
        color: #ffffff;
        background: rgba(18, 14, 34, 0.55);
        border: 1px solid rgba(184, 166, 255, 0.34);
    }}
    #FilamentFloat[live="true"] {{
        color: #ffffff;
    }}
    #FilamentBead {{
        background: transparent;
        border: none;
        padding: 0;
    }}
    QLineEdit {{
        background-color: {c['well']};
        border: 1px solid {c['edge']};
        border-radius: 8px;
        /* Vertical pad is a hair, not control_pad_y. The desk face at
           FONT_PX has a 19px line box, and these fields are locked to the
           28px row. Six pixels of pad leaves 14px and cuts the glyphs. */
        padding: {s['hair']}px {s['gap']}px;
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        selection-background-color: {c['selection']};
        min-height: {m['row'] - 8}px;
    }}
    QLineEdit:focus {{
        border: 1px solid {c['accent']};
    }}
    QPushButton {{
        background-color: {c['raised']};
        border: 1px solid {c['edge']};
        border-radius: 8px;
        padding: {s['hair']}px {s['inset']}px;
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        min-height: {m['row'] - 8}px;
    }}
    QPushButton:hover {{
        background-color: {c['button_hover_soft']};
        border-color: {c['accent']};
        color: {c['accent']};
    }}
    QPushButton:pressed {{
        background-color: {c['sunk_soft']};
    }}
    #SendButton, #AttachButton, #MicButton, #ConversationButton {{
        background: transparent;
        border: none;
        border-radius: 0;
        padding: {s['micro']}px;
    }}
    #SendButton:hover, #AttachButton:hover,
    #MicButton:hover, #ConversationButton:hover {{
        background: transparent;
        border: none;
        color: {c['accent']};
    }}
    #AttachButton:disabled, #MicButton:disabled, #ConversationButton:disabled {{
        border: none;
        background: transparent;
    }}
    /* Live capture is the one state that leaves the accent palette, because it
       is the one state where the user has to notice without looking for it. */
    #MicButton:checked, #ConversationButton:checked {{
        background: {c['live_fill']};
        border: 1px solid {c['status_amber']};
    }}
    #StopButton {{
        background: transparent;
        border: 1px solid {c['danger_edge_soft']};
        border-radius: 8px;
        padding: {s['hair']}px {s['gap']}px;
        color: {c['danger']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
    }}
    #StopButton:hover {{
        background: {c['danger_fill_soft']};
        border-color: {c['danger']};
    }}
    #RoomName {{
        color: {c['accent2']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        background: transparent;
        letter-spacing: 0;
    }}
    #RoomDetail {{
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        background: transparent;
    }}
    #RoomLeaveButton, #RoomWorldButton {{
        background: transparent;
        border: none;
        border-radius: 0;
        padding: {s['hair']}px {pad_y}px;
        color: {c['dim']};
        font-size: 12px;
    }}
    #RoomLeaveButton:hover, #RoomWorldButton:hover {{
        background: transparent;
        color: {c['accent']};
    }}
    #ComposerClear {{
        background: transparent;
        border: none;
        padding: 0;
    }}
    #ComposerClear:hover {{
        background: transparent;
    }}
    #WorldPauseResume, #WorldPauseExit {{
        background: {c['bg2']};
        border: 1px solid {c['edge_mid']};
        border-radius: 10px;
        padding: {s['inset']}px {s['plate']}px;
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        min-height: 44px;
    }}
    #WorldPauseResume:hover, #WorldPauseExit:hover {{
        background: {c['button_hover_soft']};
        color: {c['accent']};
        border-color: {c['accent']};
    }}
    #WorldPauseSettings:disabled {{
        color: {c['text_dim']};
    }}
    #DriveBrand {{
        color: {c['accent']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        background: transparent;
    }}
    #DriveStatus {{
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        background: transparent;
    }}
    /* Pause was the one cyan control in an amber application. It is the quiet
       half of a pair with #GoButton, so it is the same amber a step down in
       weight rather than a different colour entirely. */
    #PauseButton {{
        background: transparent;
        border: 1px solid {c['edge_mid']};
        border-radius: 8px;
        padding: {s['hair']}px {s['gap']}px;
        color: {c['hint']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
    }}
    #PauseButton:hover {{
        background: {c['live_fill']};
        border-color: {c['accent']};
        color: {c['accent']};
    }}
    #GoButton {{
        background: transparent;
        border: 1px solid {c['edge_strong']};
        border-radius: 8px;
        padding: {s['hair']}px {s['gap']}px;
        color: {c['accent']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
    }}
    #GoButton:hover {{
        background: {c['live_fill']};
        border-color: {c['accent']};
    }}
"""


def controls_qss() -> str:
    c = COLORS
    m = METRICS
    t = TYPE
    s = SPACE
    pad_y = control_pad_y()
    return f"""    #ConfirmCard {{
        background-color: {c['card_fill']};
        border: 1px solid {c['rim']};
        border-radius: 10px;
    }}
    #ConfirmSummary {{
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        background: transparent;
    }}
    #ConfirmDetail {{
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        background-color: {c['inset']};
        border: 1px solid {c['edge']};
        border-radius: 8px;
        padding: {pad_y}px;
    }}
    #ConfirmNote {{
        color: {c['danger']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        background: transparent;
    }}
    #ConfirmAllowTurn, #ConfirmAllowAlways {{
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        spacing: 6px;
    }}
    #ConfirmAllow, #FactApprove, #DialogConfirm {{
        min-width: 72px;
        background-color: {c['selection']};
        border: 1px solid {c['accent']};
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
    }}
    #ConfirmAllow:hover, #FactApprove:hover, #DialogConfirm:hover {{
        background-color: {c['button_hover_hot']};
        border-color: {c['accent']};
        color: {c['accent']};
    }}
    /* A destructive confirm is still an amber button — the app does not have a
       red one and inventing it here would make Delete louder than Stop. The
       note above it carries the warning, in {c['danger']}. */
    #DialogConfirm[destructive="true"] {{
        background-color: {c['danger_fill_soft']};
        border-color: {c['danger_edge']};
        color: {c['text']};
    }}
    #DialogConfirm[destructive="true"]:hover {{
        background-color: {c['danger_fill']};
        border-color: {c['danger']};
        color: {c['status_white']};
    }}
    #ConfirmSkip, #FactReject, #FactRejectAll, #FactForget, #DialogCancel {{
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        background-color: transparent;
        border: 1px solid {c['edge']};
    }}
    #ConfirmSkip:hover, #FactReject:hover, #FactRejectAll:hover,
    #FactForget:hover, #DialogCancel:hover {{
        color: {c['text']};
        border-color: {c['edge_strong']};
        background-color: {c['hover_soft']};
    }}
    #DialogCancel:focus {{
        border-color: {c['accent']};
        color: {c['text']};
    }}
    QMenu::item {{
        padding: {s['hair']}px {s['plate']}px;
        border-radius: 6px;
        min-height: {m['row']}px;
    }}
    QMenu::separator {{
        height: 1px;
        background: {c['edge']};
        margin: 6px 8px;
    }}
    QComboBox {{
        background-color: transparent;
        border: none;
        border-radius: 0;
        padding: {s['hair']}px {s['plate']}px {s['hair']}px {s['gap']}px;
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        min-height: {m['row'] - 8}px;
    }}
    #RoleSelect {{
        min-height: {m['control']}px;
        max-height: {m['control']}px;
        padding: 0 {s['inset']}px 0 {s['micro']}px;
    }}
    QComboBox::drop-down {{
        border: none;
        width: 14px;
        subcontrol-origin: padding;
        subcontrol-position: center right;
    }}
    QComboBox::down-arrow {{
        width: 8px;
        height: 8px;
    }}
    QComboBox QAbstractItemView {{
        background-color: {c['menu_fill']};
        selection-background-color: {c['hover_strong']};
        selection-color: {c['text']};
        color: {c['text']};
        border: 1px solid {c['edge']};
        border-radius: 8px;
        outline: none;
        padding: {s['micro']}px;
    }}
    QComboBox QAbstractItemView::item {{
        padding: {s['hair']}px {s['gap']}px;
        min-height: {m['row']}px;
        border-radius: 6px;
        color: {c['text']};
        background: transparent;
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
    }}
    QComboBox QAbstractItemView::item:selected,
    QComboBox QAbstractItemView::item:hover {{
        background: {c['hover_strong']};
        color: {c['text']};
    }}
    #ComboPopup {{
        background-color: {c['menu_fill']};
        border: 1px solid {c['edge']};
        border-radius: 10px;
    }}
    /* Opaque track. The global vertical bar is transparent and reads as a
       black gutter on the unstyled popup frame. */
    QComboBox QAbstractItemView QScrollBar:vertical {{
        background: {c['menu_fill']};
        width: 8px;
        margin: 4px 2px 4px 0;
        border: none;
    }}
    QComboBox QAbstractItemView QScrollBar::handle:vertical {{
        background: {c['edge_mid']};
        border-radius: 3px;
        min-height: 20px;
    }}
    #RoleSelect QAbstractItemView {{
        min-width: 88px;
    }}
    #RoleSelect QAbstractItemView QScrollBar:vertical {{
        width: 0px;
        background: {c['menu_fill']};
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 10px;
        margin: 4px;
    }}
    QScrollBar::handle:vertical {{
        background: {c['edge_mid']};
        border-radius: 4px;
        min-height: 28px;
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0;
    }}
    QScrollBar:horizontal {{
        background: transparent;
        height: 0px;
        margin: 0;
    }}
    QScrollBar::handle:horizontal {{
        background: transparent;
        height: 0px;
    }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
        width: 0;
        height: 0;
    }}
    QMenu {{
        background-color: {c['menu_fill']};
        border: 1px solid {c['edge']};
        border-radius: 10px;
        padding: {s['micro']}px;
        color: {c['text']};
    }}
    QMenu::item:selected {{
        background: {c['hover_strong']};
        border-radius: 6px;
    }}
    QSplitter::handle {{
        background-color: transparent;
        width: 1px;
        height: 1px;
    }}
    QToolTip {{
        background-color: {c['bg2']};
        color: {c['text']};
        border: 1px solid {c['edge']};
        padding: {pad_y}px {s['gap']}px;
    }}
    /* Composer attachment rail. Tiles paint themselves; QSS must not plate
       them with card_fill — that read as a full-width grey slab on Windows. */
    #AttachBar, #AttachBarScroll, #AttachBarInner, AttachmentTile {{
        background: transparent;
        border: none;
    }}
    #AttachmentTileRemove {{
        color: {c['text']};
        font-size: 12px;
        border: none;
        background: transparent;
        padding: 0;
    }}
    #AttachmentTileRemove:hover {{
        color: {c['accent']};
        background: transparent;
    }}
    #AttachmentTileRemoveOnPhoto {{
        color: {c['text']};
        font-size: 12px;
        border: none;
        background: {c['code_fill']};
        border-radius: 8px;
        padding: 0;
    }}
    #AttachmentTileRemoveOnPhoto:hover {{
        color: {c['accent']};
        background: {c['plate']};
    }}
    #AttachBarScroll QScrollBar:horizontal {{
        background: transparent;
        height: 4px;
        margin: 0;
        border: none;
    }}
    #AttachBarScroll QScrollBar::handle:horizontal {{
        background: {c['rim']};
        min-width: 24px;
        border-radius: 2px;
    }}
    #AttachBarScroll QScrollBar::add-line:horizontal,
    #AttachBarScroll QScrollBar::sub-line:horizontal {{
        width: 0;
        height: 0;
        background: transparent;
    }}
    #DropOverlay {{
        background: {c['scrim']};
        border-radius: {int(GLASS['radius'])}px;
    }}
    #DropOverlayTitle {{
        color: {c['accent']};
        background: transparent;
        font-size: 18px;
    }}
    #DropOverlayHint {{
        color: {c['text_dim']};
        background: transparent;
        font-size: 12px;
    }}
    #ChatProgress {{
        color: {c['status_amber']};
        background: transparent;
        border: none;
        border-bottom: 1px solid {c['hairline_faint']};
        font-size: {FONT_PX}px;
        padding: {s['inset']}px {s['gap']}px {s['gap']}px {s['gap']}px;
        letter-spacing: 0;
        text-decoration: none;
    }}
    #ChatProgress:hover {{
        color: {c['accent2']};
        border-bottom: 1px solid {c['hairline_mid']};
        text-decoration: none;
    }}
"""
