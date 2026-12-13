"""Calendar event editor sheet, tasks page, and scheduled jobs page."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from PySide6.QtCore import QDate, QSize, Qt, QTime, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDateEdit,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QSizePolicy,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from arelis.calendar.layout import parse_task_due
from arelis.calendar.models import CachedEvent
from arelis.jobs.store import DAY_NAMES, Job
from arelis.ui.panels.calendar_views import _row_button
from arelis.ui.theme import METRICS, SPACE, space_box


class EventSheet(QWidget):
    save_requested = Signal(dict)
    delete_requested = Signal(str)
    cancelled = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("CalendarEventSheet")
        self._event_id = ""
        self._provider = ""
        self._calendar_id = ""
        root = QVBoxLayout(self)
        root.setContentsMargins(*space_box("gap"))
        root.setSpacing(SPACE["gap"])

        self.heading = QLabel("new event")
        self.heading.setObjectName("InstrumentTitle")
        root.addWidget(self.heading)

        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(SPACE["gap"])
        form.setVerticalSpacing(SPACE["gap"])

        self.title_edit = QLineEdit()
        self.title_edit.setObjectName("InstrumentSearch")
        self.title_edit.setPlaceholderText("title")
        self.title_edit.setFixedHeight(METRICS["row"])
        form.addRow("title", self.title_edit)

        self.all_day = QCheckBox("all day")
        self.all_day.toggled.connect(self._on_all_day)
        form.addRow("", self.all_day)

        self.date_edit = QDateEdit()
        self.date_edit.setObjectName("CalendarDate")
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("yyyy-MM-dd")
        self.date_edit.setFixedHeight(METRICS["row"])
        form.addRow("date", self.date_edit)

        times = QHBoxLayout()
        times.setSpacing(8)
        self.start_time = QTimeEdit()
        self.end_time = QTimeEdit()
        for widget in (self.start_time, self.end_time):
            widget.setObjectName("CalendarTime")
            widget.setDisplayFormat("hh:mm AP")
            widget.setFixedHeight(METRICS["row"])
        times.addWidget(self.start_time)
        times.addWidget(self.end_time)
        form.addRow("time", times)

        self.location_edit = QLineEdit()
        self.location_edit.setObjectName("InstrumentSearch")
        self.location_edit.setPlaceholderText("optional")
        self.location_edit.setFixedHeight(METRICS["row"])
        form.addRow("place", self.location_edit)

        self.notes_edit = QPlainTextEdit()
        self.notes_edit.setObjectName("CalendarNotes")
        self.notes_edit.setPlaceholderText("optional notes")
        self.notes_edit.setFixedHeight(METRICS["row"] * 3)
        form.addRow("notes", self.notes_edit)
        root.addLayout(form)
        root.addStretch(1)

        row = QHBoxLayout()
        row.setSpacing(SPACE["gap"])
        self.delete_btn = _row_button("delete", tooltip="remove this event")
        self.delete_btn.setObjectName("CalendarDelete")
        self.delete_btn.clicked.connect(self._on_delete)
        self.cancel_btn = _row_button("cancel")
        self.cancel_btn.clicked.connect(self.cancelled.emit)
        self.save_btn = _row_button("save")
        self.save_btn.clicked.connect(self._on_save)
        row.addWidget(self.delete_btn)
        row.addStretch(1)
        row.addWidget(self.cancel_btn)
        row.addWidget(self.save_btn)
        root.addLayout(row)

    def open_new(self, day: date, *, hour: int | None = None) -> None:
        self._event_id = ""
        self._provider = ""
        self._calendar_id = ""
        self.heading.setText("new event")
        self.title_edit.setText("")
        self.location_edit.setText("")
        self.notes_edit.setPlainText("")
        self.all_day.setChecked(hour is None)
        self.date_edit.setDate(QDate(day.year, day.month, day.day))
        start = QTime(9 if hour is None else hour, 0)
        self.start_time.setTime(start)
        self.end_time.setTime(start.addSecs(3600))
        self.delete_btn.hide()
        self._on_all_day(self.all_day.isChecked())
        self.title_edit.setFocus()

    def open_event(self, ev: CachedEvent) -> None:
        self._event_id = ev.id
        self._provider = ev.provider
        self._calendar_id = ev.calendar_id
        self.heading.setText("edit event")
        self.title_edit.setText(ev.summary)
        self.location_edit.setText(ev.location or "")
        self.notes_edit.setPlainText(ev.description or "")
        self.all_day.setChecked(ev.all_day)
        local = ev.starts_at.astimezone() if ev.starts_at.tzinfo else ev.starts_at
        self.date_edit.setDate(QDate(local.year, local.month, local.day))
        self.start_time.setTime(QTime(local.hour, local.minute))
        end = ev.ends_at or (ev.starts_at + timedelta(hours=1))
        end = end.astimezone() if end.tzinfo else end
        self.end_time.setTime(QTime(end.hour, end.minute))
        self.delete_btn.show()
        self._on_all_day(ev.all_day)
        self.title_edit.setFocus()

    def _on_all_day(self, checked: bool) -> None:
        self.start_time.setEnabled(not checked)
        self.end_time.setEnabled(not checked)

    def _on_save(self) -> None:
        title = self.title_edit.text().strip()
        if not title:
            self.title_edit.setFocus()
            return
        qdate = self.date_edit.date()
        day = date(qdate.year(), qdate.month(), qdate.day())
        all_day = self.all_day.isChecked()
        tz = datetime.now().astimezone().tzinfo
        if all_day:
            starts = datetime(day.year, day.month, day.day, tzinfo=tz)
            ends = starts + timedelta(days=1)
        else:
            st = self.start_time.time()
            et = self.end_time.time()
            starts = datetime(day.year, day.month, day.day, st.hour(), st.minute(), tzinfo=tz)
            ends = datetime(day.year, day.month, day.day, et.hour(), et.minute(), tzinfo=tz)
            if ends <= starts:
                ends = starts + timedelta(hours=1)
        self.save_requested.emit(
            {
                "event_id": self._event_id,
                "provider": self._provider,
                "calendar_id": self._calendar_id,
                "summary": title,
                "starts_at": starts,
                "ends_at": ends,
                "all_day": all_day,
                "location": self.location_edit.text().strip(),
                "description": self.notes_edit.toPlainText().strip(),
            }
        )

    def _on_delete(self) -> None:
        if self._event_id:
            self.delete_requested.emit(self._event_id)


class TasksPage(QWidget):
    add_requested = Signal(str, str)
    status_requested = Signal(int, str)
    remove_requested = Signal(int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("CalendarTasksPage")
        root = QVBoxLayout(self)
        root.setContentsMargins(*space_box("gap"))
        root.setSpacing(SPACE["gap"])

        add = QHBoxLayout()
        add.setContentsMargins(0, 0, 0, 0)
        add.setSpacing(SPACE["gap"])
        self.title_edit = QLineEdit()
        self.title_edit.setObjectName("InstrumentSearch")
        self.title_edit.setPlaceholderText("new task")
        self.title_edit.setFixedHeight(METRICS["row"])
        self.title_edit.returnPressed.connect(self._on_add)
        self.due_edit = QLineEdit()
        self.due_edit.setObjectName("InstrumentSearch")
        self.due_edit.setPlaceholderText("due YYYY-MM-DD")
        self.due_edit.setFixedHeight(METRICS["row"])
        self.due_edit.setMaximumWidth(160)
        self.add_btn = _row_button("add")
        self.add_btn.clicked.connect(self._on_add)
        add.addWidget(self.title_edit, stretch=1)
        add.addWidget(self.due_edit)
        add.addWidget(self.add_btn)
        root.addLayout(add)

        self.show_done = QCheckBox("show done")
        self.show_done.toggled.connect(self._rebuild)
        root.addWidget(self.show_done)

        self.list = QListWidget()
        self.list.setObjectName("CalendarTaskList")
        self.list.setSpacing(SPACE["gap"])
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        root.addWidget(self.list, stretch=1)
        self._tasks: list[dict[str, Any]] = []

    def set_tasks(self, tasks: list[dict[str, Any]]) -> None:
        self._tasks = list(tasks)
        self._rebuild()

    def _rebuild(self) -> None:
        self.list.clear()
        show_done = self.show_done.isChecked()
        rows = [
            row
            for row in self._tasks
            if show_done or str(row.get("status") or "open") == "open"
        ]
        if not rows:
            item = QListWidgetItem("no open tasks")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.list.addItem(item)
            return
        for row in rows:
            widget = QWidget()
            widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            line = QHBoxLayout(widget)
            line.setContentsMargins(*space_box("gap", "micro"))
            line.setSpacing(SPACE["gap"])
            check = QCheckBox()
            tid = int(row["id"])
            check.blockSignals(True)
            check.setChecked(str(row.get("status")) == "done")
            check.blockSignals(False)
            check.toggled.connect(
                lambda checked, task_id=tid: self.status_requested.emit(
                    task_id, "done" if checked else "open"
                )
            )
            title = QLabel(str(row.get("title") or ""))
            title.setObjectName("CalendarTaskTitle")
            title.setMinimumWidth(0)
            due = parse_task_due(row.get("due"))
            due_l = QLabel(due.isoformat() if due else "")
            due_l.setObjectName("InstrumentHint")
            due_l.setContentsMargins(0, 0, SPACE["micro"], 0)
            remove = _row_button("remove")
            remove.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            remove.clicked.connect(lambda _=False, task_id=tid: self.remove_requested.emit(task_id))
            line.addWidget(check)
            line.addWidget(title, stretch=1)
            if due:
                line.addWidget(due_l)
            line.addWidget(remove)
            item = QListWidgetItem()
            item.setSizeHint(
                widget.sizeHint().expandedTo(
                    QSize(100, METRICS["row"] + SPACE["micro"] * 2)
                )
            )
            self.list.addItem(item)
            self.list.setItemWidget(item, widget)

    def _on_add(self) -> None:
        title = self.title_edit.text().strip()
        if not title:
            return
        self.add_requested.emit(title, self.due_edit.text().strip())
        self.title_edit.clear()


class JobsPage(QWidget):
    """Windows automations: a prompt, a time, and where the result is mailed."""

    save_requested = Signal(dict)
    delete_requested = Signal(str)
    run_now_requested = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("CalendarJobsPage")
        self._jobs: list[Job] = []
        self._job_id = ""
        self._filling = False

        root = QVBoxLayout(self)
        root.setContentsMargins(*space_box("gap"))
        root.setSpacing(SPACE["gap"])

        hint = QLabel(
            "Arelis jobs. They run on this PC even if the window is closed, "
            "and email you the result. Chores (buy milk) live on the tasks tab."
        )
        hint.setObjectName("InstrumentHint")
        hint.setWordWrap(True)
        root.addWidget(hint)

        self.list = QListWidget()
        self.list.setObjectName("CalendarJobList")
        self.list.setSpacing(SPACE["micro"])
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.currentRowChanged.connect(self._on_row)
        root.addWidget(self.list, stretch=1)

        actions = QHBoxLayout()
        actions.setSpacing(SPACE["gap"])
        self.new_btn = _row_button("new")
        self.new_btn.clicked.connect(self._on_new)
        self.save_btn = _row_button("save")
        self.save_btn.clicked.connect(self._on_save)
        self.run_btn = _row_button("run now")
        self.run_btn.clicked.connect(self._on_run)
        self.delete_btn = _row_button("delete")
        self.delete_btn.setObjectName("CalendarDelete")
        self.delete_btn.clicked.connect(self._on_delete)
        actions.addWidget(self.new_btn)
        actions.addWidget(self.save_btn)
        actions.addWidget(self.run_btn)
        actions.addWidget(self.delete_btn)
        actions.addStretch(1)
        root.addLayout(actions)

        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(SPACE["gap"])
        self.name_edit = QLineEdit()
        self.name_edit.setObjectName("InstrumentSearch")
        self.name_edit.setPlaceholderText("name")
        self.name_edit.setFixedHeight(METRICS["row"])
        self.time_edit = QLineEdit()
        self.time_edit.setObjectName("InstrumentSearch")
        self.time_edit.setPlaceholderText("9am")
        self.time_edit.setFixedHeight(METRICS["row"])
        self.days_edit = QLineEdit()
        self.days_edit.setObjectName("InstrumentSearch")
        self.days_edit.setPlaceholderText("daily")
        self.days_edit.setFixedHeight(METRICS["row"])
        when = QHBoxLayout()
        when.setContentsMargins(0, 0, 0, 0)
        when.setSpacing(SPACE["gap"])
        when.addWidget(self.time_edit)
        when.addWidget(self.days_edit)
        when_wrap = QWidget()
        when_wrap.setLayout(when)
        self.date_edit = QLineEdit()
        self.date_edit.setObjectName("InstrumentSearch")
        self.date_edit.setPlaceholderText("one-off date, or blank")
        self.date_edit.setFixedHeight(METRICS["row"])
        self.month_edit = QLineEdit()
        self.month_edit.setObjectName("InstrumentSearch")
        self.month_edit.setPlaceholderText("monthly day, or blank")
        self.month_edit.setFixedHeight(METRICS["row"])
        extra = QHBoxLayout()
        extra.setContentsMargins(0, 0, 0, 0)
        extra.setSpacing(SPACE["gap"])
        extra.addWidget(self.date_edit)
        extra.addWidget(self.month_edit)
        extra_wrap = QWidget()
        extra_wrap.setLayout(extra)
        self.recipient_edit = QLineEdit()
        self.recipient_edit.setObjectName("InstrumentSearch")
        self.recipient_edit.setPlaceholderText("email, or blank for you")
        self.recipient_edit.setFixedHeight(METRICS["row"])
        self.enabled = QCheckBox("enabled")
        self.enabled.setChecked(True)
        self.prompt_edit = QPlainTextEdit()
        self.prompt_edit.setObjectName("CalendarJobPrompt")
        self.prompt_edit.setPlaceholderText("what to do each time, written as a fresh ask")
        self.prompt_edit.setMinimumHeight(72)
        self.last_label = QLabel("")
        self.last_label.setObjectName("InstrumentHint")
        self.last_label.setWordWrap(True)
        form.addRow("name", self.name_edit)
        form.addRow("when", when_wrap)
        form.addRow("once / month", extra_wrap)
        form.addRow("to", self.recipient_edit)
        form.addRow("", self.enabled)
        form.addRow("does", self.prompt_edit)
        form.addRow("", self.last_label)
        root.addLayout(form)
        self._on_new()

    def current_id(self) -> str:
        return self._job_id

    def set_jobs(self, jobs: list[Job], *, select_id: str = "") -> None:
        wanted = (select_id or self._job_id).strip()
        self._jobs = list(jobs)
        self._filling = True
        self.list.blockSignals(True)
        self.list.clear()
        if not self._jobs:
            item = QListWidgetItem("no scheduled jobs")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.list.addItem(item)
            self.list.blockSignals(False)
            self._filling = False
            self._on_new()
            return
        select_row = 0
        for index, job in enumerate(self._jobs):
            state = "" if job.enabled else " (disabled)"
            last = ""
            if job.last_run:
                last = f"\nlast {job.last_run}: {job.last_status or 'unknown'}"
            text = f"{job.name}{state}\n{job.schedule_text()}{last}"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, job.id)
            self.list.addItem(item)
            if wanted and job.id == wanted:
                select_row = index
        self.list.setCurrentRow(select_row)
        self.list.blockSignals(False)
        self._filling = False
        self._load_job(self._jobs[select_row])

    def _on_row(self, row: int) -> None:
        if self._filling or row < 0 or row >= len(self._jobs):
            return
        self._load_job(self._jobs[row])

    def _load_job(self, job: Job) -> None:
        self._job_id = job.id
        self.name_edit.setText(job.name)
        self.time_edit.setText(", ".join(job.times))
        if job.repeat == "weekly":
            self.days_edit.setText(_days_field(job.days))
        else:
            self.days_edit.clear()
        self.date_edit.setText(job.date if job.repeat == "once" else "")
        self.month_edit.setText(
            ",".join(str(d) for d in job.days_of_month) if job.repeat == "monthly" else ""
        )
        self.recipient_edit.setText(job.recipient)
        self.enabled.setChecked(job.enabled)
        self.prompt_edit.setPlainText(job.prompt)
        who = job.recipient or "you"
        last = ""
        if job.last_run:
            last = f" Last run {job.last_run}: {job.last_status or 'unknown'}."
        self.last_label.setText(f"[{job.id}] emails {who}.{last}")
        self.run_btn.setEnabled(True)
        self.delete_btn.setEnabled(True)

    def _on_new(self) -> None:
        self._job_id = ""
        self.list.clearSelection()
        self.name_edit.clear()
        self.time_edit.setText("9am")
        self.days_edit.setText("daily")
        self.date_edit.clear()
        self.month_edit.clear()
        self.recipient_edit.clear()
        self.enabled.setChecked(True)
        self.prompt_edit.clear()
        self.last_label.setText("New job. Save registers it with Windows.")
        self.run_btn.setEnabled(False)
        self.delete_btn.setEnabled(False)

    def set_note(self, text: str) -> None:
        self.last_label.setText(text)

    def _on_save(self) -> None:
        name = self.name_edit.text().strip()
        prompt = self.prompt_edit.toPlainText().strip()
        if not prompt:
            return
        self.save_requested.emit(
            {
                "id": self._job_id,
                "name": name,
                "prompt": prompt,
                "time": self.time_edit.text().strip(),
                "days": self.days_edit.text().strip(),
                "date": self.date_edit.text().strip(),
                "day_of_month": self.month_edit.text().strip(),
                "recipient": self.recipient_edit.text().strip(),
                "enabled": self.enabled.isChecked(),
            }
        )

    def _on_delete(self) -> None:
        if self._job_id:
            self.delete_requested.emit(self._job_id)

    def _on_run(self) -> None:
        if self._job_id:
            self.run_now_requested.emit(self._job_id)


def _days_field(days: list[str]) -> str:
    names = list(DAY_NAMES)
    if days == names:
        return "daily"
    if days == names[:5]:
        return "weekdays"
    if days == names[5:]:
        return "weekends"
    return ",".join(d[:3] for d in days)
