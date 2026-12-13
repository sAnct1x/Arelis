from __future__ import annotations

from arelis.ui.theme_tokens import (
    COLORS,
    FONT_PX,
    METRICS,
    SPACE,
    TYPE,
    control_pad_y,
)


def panels_qss() -> str:
    c = COLORS
    m = METRICS
    t = TYPE
    s = SPACE
    pad_y = control_pad_y()
    return f"""    /* Contacts is a hole in the glass on both pages — the people list and the
       card read as one layer of the plate, same as the notifications inbox.
       These containers must stay plain: a background here is only ever drawn
       because none of them sets WA_OpaquePaintEvent (see panels/contacts.py). */
    #ContactsPanel, #ContactsStack, #ContactsListPage, #ContactsCardPage,
    #ContactsCardScroll, #ContactsCardViewport, #ContactsFormHost {{
        background: transparent;
        border: none;
    }}
    /* Glass lists — no native inset wells; no H-scroll gutters.
       BrowseList is here rather than on #OutputView, which is the code editor
       rule: filenames were being set in the mono face because the workspace
       dock borrowed the editor's object name to get a transparent background. */
    #HistoryList, #FactsList, #ActiveFactsList, #NotificationsList,
    #ContactsList, #BrowseList, #DeskList {{
        background: transparent;
        border: none;
        outline: none;
        padding: {s['hair']}px 0;
        color: {c['text']};
        font-size: 12px;
        show-decoration-selected: 1;
    }}
    #BrowseList::item, #HistoryList::item, #FactsList::item,
    #ActiveFactsList::item, #DeskList::item,
    #NotificationsList::item, #ContactsList::item {{
        background: transparent;
        border: none;
        outline: none;
        border-radius: 10px;
        padding: {s['gap']}px {s['inset']}px;
        margin: 1px 0;
        color: {c['text']};
    }}
    #FactsList::item, #ActiveFactsList::item {{
        /* Long facts wrap inside the dock instead of clipping mid-word. */
        padding: {s['gap']}px {s['inset']}px;
    }}
    #BrowseList::item:hover, #HistoryList::item:hover, #FactsList::item:hover,
    #ActiveFactsList::item:hover, #DeskList::item:hover,
    #NotificationsList::item:hover, #ContactsList::item:hover {{
        background: {c['row_hover']};
        border-color: transparent;
    }}
    #BrowseList::item:selected, #HistoryList::item:selected,
    #FactsList::item:selected, #DeskList::item:selected,
    #ActiveFactsList::item:selected, #NotificationsList::item:selected,
    #ContactsList::item:selected {{
        background: {c['row_selected']};
        border-color: transparent;
        color: {c['text']};
    }}
    /* Seated chat — a lamp, not a brick. Keep the wash when the composer
       has focus; Fusion paints this instead of a native Windows plate. */
    #HistoryList::item:selected,
    #HistoryList::item:selected:active,
    #HistoryList::item:selected:!active {{
        background: {c['row_selected']};
        border: none;
        color: {c['text']};
    }}
    #InstrumentTitle {{
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        letter-spacing: {t['track_mid']};
        background: transparent;
        padding: 0 0 {s['hair']}px {s['hair']}px;
    }}
    #CalendarTabs {{
        background: transparent;
        border: none;
    }}
    #CalendarTabs::pane {{
        border: none;
        background: transparent;
        top: {s['gap']}px;
        padding: 0;
    }}
    #CalendarTabBody, #CalendarTasksPage, #CalendarJobsPage, #CalendarEventSheet {{
        background: transparent;
        border: none;
    }}
    #CalendarTabs QTabBar {{
        background: transparent;
    }}
    #CalendarTabs QTabBar::tab {{
        background-color: {c['raised']};
        border: 1px solid {c['edge']};
        border-radius: 8px;
        color: {c['text_dim']};
        padding: {pad_y}px {s['plate']}px;
        margin-right: {s['gap']}px;
        margin-bottom: {s['micro']}px;
        min-width: 52px;
    }}
    #CalendarTabs QTabBar::tab:hover {{
        color: {c['accent']};
        border-color: {c['edge_strong']};
        background: {c['hover']};
    }}
    #CalendarTabs QTabBar::tab:selected {{
        color: {c['accent2']};
        border-color: {c['edge_hot']};
        background: {c['tab_selected']};
    }}
    #CalendarMonthTitle {{
        color: {c['accent2']};
        font-size: 15px;
        letter-spacing: 0;
        background: transparent;
        padding: 0 {s['gap']}px;
    }}
    #CalendarDate, #CalendarTime {{
        background-color: {c['well']};
        border: 1px solid {c['edge']};
        border-radius: 8px;
        color: {c['text']};
        padding: {s['hair']}px {s['gap']}px;
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        min-height: {m['row'] - 8}px;
    }}
    #CalendarDate:focus, #CalendarTime:focus {{
        border: 1px solid {c['accent']};
        background-color: {c['well_focus']};
    }}
    #CalendarAgendaList, #CalendarTaskList, #CalendarJobList {{
        background-color: {c['well']};
        border: 1px solid {c['edge']};
        border-radius: 8px;
        color: {c['text']};
        outline: none;
        padding: {s['inset']}px;
    }}
    #CalendarAgendaList::item, #CalendarJobList::item {{
        color: {c['text']};
        padding: {pad_y}px {s['gap']}px;
        border-radius: 6px;
    }}
    /* Custom row widgets own their pad. QSS item padding here clips
       the remove button into the next row. */
    #CalendarTaskList::item {{
        color: {c['text']};
        padding: 0;
        border-radius: 6px;
    }}
    #CalendarAgendaList::item:selected,
    #CalendarTaskList::item:selected,
    #CalendarJobList::item:selected {{
        background-color: {c['tab_selected']};
        color: {c['accent2']};
    }}
    #CalendarAgendaList::item:hover, #CalendarTaskList::item:hover, #CalendarJobList::item:hover {{
        background-color: {c['hover_strong']};
        color: {c['accent']};
    }}
    #CalendarTaskTitle {{
        color: {c['text']};
        background: transparent;
        font-size: {FONT_PX}px;
    }}
    #CalendarJobPrompt {{
        background-color: {c['well']};
        border: 1px solid {c['edge']};
        border-radius: 8px;
        color: {c['text']};
        padding: {pad_y}px {s['gap']}px;
        font-size: {FONT_PX}px;
    }}
    #CalendarDelete {{
        background-color: {c['danger_fill_soft']};
        border: 1px solid {c['danger_edge_soft']};
        color: {c['danger']};
    }}
    #CalendarDelete:hover {{
        background-color: {c['danger_fill']};
        border-color: {c['danger_edge']};
        color: {c['danger']};
    }}
    #CalendarEventSheet QLabel, #CalendarJobsPage QLabel {{
        color: {c['text_dim']};
        background: transparent;
    }}
    #InstrumentHint {{
        color: {c['hint']};
        font-size: 12px;
        background: transparent;
        padding: 0 0 {s['hair']}px {s['hair']}px;
        border: none;
    }}
    #HistoryEmpty {{
        color: {c['text_muted']};
        font-size: 12px;
        background: transparent;
        padding: {s['stage']}px {s['inset']}px {s['inset']}px {s['inset']}px;
        border: none;
    }}
    #DeskEmpty {{
        color: {c['hint']};
        font-size: 13px;
        background: transparent;
        padding: 0 {s['gap']}px;
        border: none;
    }}
    #DeskEmptyFace {{
        background: transparent;
        border: none;
    }}
    #DeskEmptyTitle {{
        color: {c['text']};
        font-size: 16px;
        background: transparent;
        border: none;
        padding: 0 0 {s['hair']}px 0;
    }}
    #DeskHint {{
        color: {c['dim']};
        font-size: 12px;
        background: transparent;
        padding: 0 {s['micro']}px;
        border: none;
    }}
    #DeskPreview {{
        font-size: 13px;
        background-color: transparent;
        border: none;
        color: {c['text']};
        padding: {s['gap']}px {s['hair']}px;
    }}
    #SmsChatScroll, #SmsChatThread {{
        background: {c['panel_fill']};
        border: none;
    }}
    #SmsBubbleIn {{
        color: {c['text']};
        font-size: {FONT_PX}px;
        background: {c['raised']};
        border: 1px solid {c['edge']};
        border-radius: 10px;
        padding: {s['gap']}px {s['inset']}px;
    }}
    #SmsBubbleOut {{
        color: {c['accent2']};
        font-size: {FONT_PX}px;
        background: {c['raised_warm']};
        border: 1px solid {c['edge_mid']};
        border-radius: 10px;
        padding: {s['gap']}px {s['inset']}px;
    }}
    #SmsBubbleSys {{
        color: {c['text_dim']};
        font-size: 12px;
        background: transparent;
        border: none;
        padding: {s['micro']}px {s['hair']}px;
    }}
    #SmsBubbleIn QLabel, #SmsBubbleOut QLabel {{
        background: transparent;
        border: none;
        color: inherit;
        padding: 0;
    }}
    #SmsBubbleIn a, #SmsBubbleOut a, #SmsBubbleBody a {{
        color: {c['accent']};
        text-decoration: underline;
    }}
    #SmsPhotoChip {{
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        background: {c['card_fill']};
        border: 1px solid {c['edge']};
        border-radius: 10px;
        padding: {s['micro']}px {s['gap']}px;
    }}
    #SmsBubbleImage {{
        background: transparent;
        border: none;
        padding: 0;
    }}
    #NotificationDetail {{
        color: {c['text']};
        font-size: {FONT_PX}px;
        background: {c['raised']};
        border: 1px solid {c['edge_mid']};
        border-radius: 8px;
        padding: {s['inset']}px {s['inset']}px;
    }}
    #InstrumentSearch {{
        background-color: {c['well']};
        border: 1px solid {c['edge']};
        border-radius: 8px;
        padding: {s['hair']}px {s['gap']}px;
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        selection-background-color: {c['selection']};
    }}
    #InstrumentSearch:focus {{
        border: 1px solid {c['accent']};
        background-color: {c['well_focus']};
    }}
    /* A picker beside a filled field has to be a filled field too, or it reads
       as an unstyled hole in the row — which is what the workspace project
       combo and the camera device combo were. Same well as #InstrumentSearch
       plus the drop-down chrome a QLineEdit rule cannot give a QComboBox. */
    #InstrumentCombo {{
        background-color: {c['well']};
        border: 1px solid {c['edge']};
        border-radius: 8px;
        padding: {s['hair']}px {m['icon'] - 2}px {s['hair']}px {s['gap']}px;
        color: {c['text']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        min-height: {m['row'] - 8}px;
    }}
    #InstrumentCombo:hover {{
        border-color: {c['edge_mid']};
        background-color: {c['well_focus']};
    }}
    #InstrumentCombo:focus, #InstrumentCombo:on {{
        border: 1px solid {c['accent']};
        background-color: {c['well_focus']};
    }}
    #InstrumentCombo:disabled {{
        color: {c['text_dim']};
        border-color: {c['edge_soft']};
    }}
    #InstrumentCombo::drop-down {{
        border: none;
        width: 18px;
        subcontrol-origin: padding;
        subcontrol-position: center right;
    }}
    /* The row is 28px including the 1px border. min/max here are the
       content box — padding used to steal another 8px and land on 26. */
    #InstrumentAction {{
        background-color: {c['button_fill']};
        border: 1px solid {c['edge_mid']};
        border-radius: 8px;
        padding: 0 {s['gap']}px;
        color: {c['accent2']};
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        min-height: {m['row'] - 2}px;
        max-height: {m['row'] - 2}px;
    }}
    #InstrumentAction:hover {{
        background-color: {c['button_hover']};
        border-color: {c['accent']};
        color: {c['accent']};
    }}
    #InstrumentAction:pressed {{
        background-color: {c['sunk']};
    }}
    #InstrumentAction:checked {{
        background-color: {c['tab_selected']};
        border-color: {c['accent']};
        color: {c['accent']};
    }}
    /* Square siblings of #InstrumentAction. Padding 0 so the glyph sits
       in the same 28px row without the word-button's horizontal inset. */
    QToolButton#InstrumentIcon {{
        background-color: {c['button_fill']};
        border: 1px solid {c['edge_mid']};
        border-radius: 8px;
        padding: 0;
        color: {c['accent2']};
        min-width: {m['row'] - 2}px;
        max-width: {m['row'] - 2}px;
        min-height: {m['row'] - 2}px;
        max-height: {m['row'] - 2}px;
    }}
    QToolButton#InstrumentIcon:hover {{
        background-color: {c['button_hover']};
        border-color: {c['accent']};
    }}
    QToolButton#InstrumentIcon:pressed {{
        background-color: {c['sunk']};
    }}
    QDockWidget {{
        color: {c['text_dim']};
        background: transparent;
        border: none;
        titlebar-close-icon: none;
    }}
    QDockWidget::title {{
        background: transparent;
        border: none;
        padding: 0;
        margin: 0px;
        height: 0px;
    }}
    QDockWidget > QWidget {{
        background: transparent;
        border: none;
    }}
    QMainWindow::separator {{
        background: {c['hairline_mid']};
        width: 1px;
        height: 1px;
    }}
    QDockWidget QTabBar, #DockTabBar {{
        background: transparent;
    }}
    QDockWidget QTabBar::tab, #DockTabBar::tab {{
        background-color: {c['raised']};
        color: {c['text_dim']};
        border: 1px solid {c['edge']};
        border-radius: 8px;
        padding: {pad_y}px {s['plate']}px;
        font-size: {FONT_PX}px;
        font-weight: {t['body_weight']};
        letter-spacing: {t['track_mid']};
        margin-right: 4px;
    }}
    QDockWidget QTabBar::tab:selected, #DockTabBar::tab:selected {{
        color: {c['accent2']};
        background-color: {c['tab_selected']};
        border-color: {c['edge_hot']};
    }}
    QDockWidget QTabBar::tab:hover, #DockTabBar::tab:hover {{
        color: {c['accent']};
        background-color: {c['hover_strong']};
        border-color: {c['edge_strong']};
    }}
"""
