"""Orbit-void calendar tile: month/week/day/agenda plus tasks and jobs."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from arelis.calendar.layout import month_cells, month_title, week_cells
from arelis.calendar.models import CachedEvent
from arelis.calendar.store import CalendarStore
from arelis.jobs.store import load_jobs
from arelis.memory.store import MemoryStore
from arelis.ui.panels.calendar_pages import EventSheet, JobsPage, TasksPage
from arelis.ui.panels.calendar_views import (
    MONTH_EVENT_CAP,
    CalendarAgendaView,
    CalendarDayView,
    CalendarMonthView,
    CalendarWeekView,
    _group,
    _GroupFlow,
    _row_button,
    leftover_label,
    sync_chip_mark,
)
from arelis.ui.theme import SPACE, space_box

CHROME_TILE_SIZE = (1100, 800)
_VIEWS = ("month", "week", "day", "agenda")

__all__ = [
    "CHROME_TILE_SIZE",
    "MONTH_EVENT_CAP",
    "CalendarAgendaView",
    "CalendarDayView",
    "CalendarMonthView",
    "CalendarPanel",
    "CalendarWeekView",
    "EventSheet",
    "JobsPage",
    "TasksPage",
    "leftover_label",
    "sync_chip_mark",
]


class CalendarPanel(QWidget):
    create_requested = Signal(dict)
    update_requested = Signal(dict)
    delete_requested = Signal(str)
    sync_requested = Signal()
    auth_requested = Signal()
    task_add_requested = Signal(str, str)
    task_status_requested = Signal(int, str)
    task_remove_requested = Signal(int)
    job_save_requested = Signal(dict)
    job_delete_requested = Signal(str)
    job_run_requested = Signal(str)

    def __init__(self, parent=None, *, memory: MemoryStore | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("CalendarPanel")
        self._memory = memory
        self._anchor = date.today()
        self._view = "month"
        self._events: list[CachedEvent] = []
        self._tasks: list[dict[str, Any]] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(SPACE["gap"])

        self.tabs = QTabWidget()
        self.tabs.setObjectName("CalendarTabs")
        self.tabs.setDocumentMode(True)
        root.addWidget(self.tabs)

        calendar_page = QWidget()
        calendar_page.setObjectName("CalendarTabBody")
        cal_layout = QVBoxLayout(calendar_page)
        cal_layout.setContentsMargins(*space_box("gap"))
        cal_layout.setSpacing(SPACE["gap"])

        self.prev_btn = _row_button("prev")
        self.today_btn = _row_button("today")
        self.next_btn = _row_button("next")
        self.prev_btn.clicked.connect(lambda: self._shift(-1))
        self.next_btn.clicked.connect(lambda: self._shift(1))
        self.today_btn.clicked.connect(self._go_today)
        self.title_label = QLabel(month_title(self._anchor))
        self.title_label.setObjectName("CalendarMonthTitle")

        self._view_group = QButtonGroup(self)
        self._view_group.setExclusive(True)
        self._view_btns: dict[str, QPushButton] = {}
        for name in _VIEWS:
            btn = _row_button(name)
            btn.setCheckable(True)
            btn.setChecked(name == "month")
            btn.clicked.connect(lambda _=False, view=name: self._set_view(view))
            self._view_group.addButton(btn)
            self._view_btns[name] = btn

        self.sign_in_btn = _row_button(
            "sign in", tooltip="Open Google in the browser to connect or refresh"
        )
        self.sign_in_btn.clicked.connect(self.auth_requested.emit)
        self.sync_btn = _row_button("sync", tooltip="pull from Google")
        self.sync_btn.clicked.connect(self.sync_requested.emit)
        self.new_btn = _row_button("new")
        self.new_btn.clicked.connect(lambda: self._open_new(self._anchor))
        self.status = QLabel("")
        self.status.setObjectName("InstrumentHint")
        bar_host = QWidget()
        bar = _GroupFlow(bar_host, SPACE["gap"])
        bar.addWidget(
            _group(
                self.prev_btn,
                self.today_btn,
                self.next_btn,
                self.title_label,
                stretch=self.title_label,
            )
        )
        bar.addWidget(_group(*self._view_btns.values()))
        bar.addWidget(_group(self.status, self.sign_in_btn, self.sync_btn, self.new_btn))
        cal_layout.addWidget(bar_host)

        self.views = QStackedWidget()
        self.month_view = CalendarMonthView()
        self.week_view = CalendarWeekView()
        self.day_view = CalendarDayView()
        self.agenda_view = CalendarAgendaView()
        self.sheet = EventSheet()
        for widget in (
            self.month_view,
            self.week_view,
            self.day_view,
            self.agenda_view,
            self.sheet,
        ):
            widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            self.views.addWidget(widget)
        cal_layout.addWidget(self.views, stretch=1)

        self.month_view.cell_clicked.connect(self._open_new)
        self.month_view.event_clicked.connect(self._open_event)
        self.month_view.task_clicked.connect(lambda _task: self.tabs.setCurrentIndex(1))
        self.week_view.event_clicked.connect(self._open_event)
        self.week_view.slot_clicked.connect(self._open_slot)
        self.day_view.event_clicked.connect(self._open_event)
        self.day_view.slot_clicked.connect(self._open_slot)
        self.agenda_view.event_clicked.connect(self._open_event)
        self.sheet.save_requested.connect(self._on_sheet_save)
        self.sheet.delete_requested.connect(self.delete_requested.emit)
        self.sheet.cancelled.connect(self._close_sheet)

        self.tabs.addTab(calendar_page, "calendar")

        self.tasks_page = TasksPage()
        self.tasks_page.add_requested.connect(self.task_add_requested.emit)
        self.tasks_page.status_requested.connect(self.task_status_requested.emit)
        self.tasks_page.remove_requested.connect(self.task_remove_requested.emit)
        self.tabs.addTab(self.tasks_page, "tasks")

        self.jobs_page = JobsPage()
        self.jobs_page.save_requested.connect(self.job_save_requested.emit)
        self.jobs_page.delete_requested.connect(self.job_delete_requested.emit)
        self.jobs_page.run_now_requested.connect(self.job_run_requested.emit)
        self.tabs.addTab(self.jobs_page, "jobs")

        self.reload()

    def set_status(self, text: str, *, failed: bool = False) -> None:
        self.status.setText(text)
        self.status.setProperty("failed", "1" if failed else "0")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def set_sign_in_busy(self, busy: bool) -> None:
        self.sign_in_btn.setEnabled(not busy)
        self.sign_in_btn.setText("signing in…" if busy else "sign in")

    def reload(self) -> None:
        start, end = self._window()
        store = CalendarStore()
        try:
            self._events = store.list_range(start, end)
        finally:
            store.close()
        self.reload_tasks()
        self.reload_jobs()
        self._paint()

    def reload_tasks(self) -> None:
        if self._memory is None:
            self._tasks = []
        else:
            try:
                self._tasks = self._memory.list_tasks(status=None, limit=200)
            except Exception:
                self._tasks = []
        self.tasks_page.set_tasks(self._tasks)
        self._paint()

    def reload_jobs(self, *, select_id: str = "") -> None:
        try:
            jobs = load_jobs()
        except Exception:
            jobs = []
        self.jobs_page.set_jobs(jobs, select_id=select_id)
        try:
            from arelis.mail import load_account

            if load_account() is None:
                self.jobs_page.set_note(
                    "Jobs that email you need mail in Settings → notify."
                )
        except Exception:
            pass

    def show_jobs_tab(self) -> None:
        self.tabs.setCurrentWidget(self.jobs_page)

    def show_tasks_tab(self) -> None:
        self.tabs.setCurrentWidget(self.tasks_page)

    def show_day(self, day: date) -> None:
        """Jump the calendar tab to that day (notification click)."""
        self.tabs.setCurrentIndex(0)
        self._close_sheet()
        self._anchor = day
        self._set_view("day")

    def show_event(self, event_id: str) -> bool:
        """Open the event sheet when that id is already on the tile."""
        key = (event_id or "").strip()
        if not key:
            return False
        ev = next(
            (item for item in self._events if item.id == key or item.raw_id == key),
            None,
        )
        if ev is None:
            return False
        self.tabs.setCurrentIndex(0)
        self._anchor = ev.starts_at.date()
        self.reload()
        self._open_event(ev)
        return True

    def set_events(self, events: list[CachedEvent]) -> None:
        """Test hook: skip the cache and paint these events."""
        self._events = list(events)
        self._paint()

    def _window(self) -> tuple[date, date]:
        if self._view == "week":
            days = week_cells(self._anchor)
            return days[0], days[-1]
        if self._view == "day":
            return self._anchor, self._anchor
        if self._view == "agenda":
            return self._anchor, self._anchor + timedelta(days=21)
        cells = month_cells(self._anchor.year, self._anchor.month)
        return cells[0], cells[-1]

    def _paint(self) -> None:
        if self._view == "month":
            title = month_title(self._anchor)
        else:
            title = self._anchor.strftime("%A, %d %B").lower()
        self.title_label.setText(title)
        for view in (self.month_view, self.week_view, self.day_view, self.agenda_view):
            view.set_anchor(self._anchor)
            view.set_events(self._events)
        self.month_view.set_tasks(self._tasks)

    def _set_view(self, name: str) -> None:
        self._view = name
        for key, btn in self._view_btns.items():
            btn.setChecked(key == name)
        index = _VIEWS.index(name)
        self.views.setCurrentIndex(index)
        self.reload()

    def _shift(self, delta: int) -> None:
        self._close_sheet()
        if self._view == "month":
            month = self._anchor.month + delta
            year = self._anchor.year
            while month < 1:
                month += 12
                year -= 1
            while month > 12:
                month -= 12
                year += 1
            self._anchor = date(year, month, 1)
        elif self._view == "week":
            self._anchor = self._anchor + timedelta(days=7 * delta)
        else:
            self._anchor = self._anchor + timedelta(days=delta)
        self.reload()

    def _go_today(self) -> None:
        self._close_sheet()
        self._anchor = date.today()
        self.reload()

    def _open_new(self, day: date, hour: int | None = None) -> None:
        self._anchor = day
        self.sheet.open_new(day, hour=hour)
        self.views.setCurrentWidget(self.sheet)

    def _open_slot(self, day: date, hour: int) -> None:
        self._open_new(day, hour)

    def _open_event(self, ev: CachedEvent) -> None:
        self.sheet.open_event(ev)
        self.views.setCurrentWidget(self.sheet)

    def _close_sheet(self) -> None:
        index = _VIEWS.index(self._view)
        self.views.setCurrentIndex(index)

    def _on_sheet_save(self, payload: dict[str, Any]) -> None:
        if payload.get("event_id"):
            self.update_requested.emit(payload)
        else:
            self.create_requested.emit(payload)
        self._close_sheet()
