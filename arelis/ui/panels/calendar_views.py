"""Calendar grid, timeline, and agenda views plus shared layout helpers."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from PySide6.QtCore import QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLayout,
    QLayoutItem,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from arelis.calendar.layout import (
    WEEKDAY_LABELS,
    event_spans_day,
    events_on_day,
    format_event_time,
    month_cells,
    tasks_due_on_day,
    week_cells,
)
from arelis.calendar.models import CachedEvent
from arelis.ui.theme import METRICS, SPACE, color

_HOUR_START = 6
_HOUR_END = 22
MONTH_EVENT_CAP = 3


def leftover_label(count: int) -> str:
    return f"+{count} more"


def sync_chip_mark(sync_state: str) -> str:
    if sync_state == "pending":
        return " · queued"
    if sync_state == "failed":
        return " · failed"
    return ""


def _c(name: str) -> QColor:
    return color(name)


class _Hit:
    __slots__ = ("kind", "payload", "rect")

    def __init__(self, rect: QRect, kind: str, payload: Any) -> None:
        self.rect = rect
        self.kind = kind
        self.payload = payload


def _row_button(text: str, *, tooltip: str = "") -> QPushButton:
    btn = QPushButton(text)
    btn.setObjectName("InstrumentAction")
    btn.setFixedHeight(METRICS["row"])
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    if tooltip:
        btn.setToolTip(tooltip)
    return btn


class _GroupFlow(QLayout):
    """Button groups in a row that wraps whole groups onto the next line.

    A Filament days tile is 360 px wide, below the bar's one-row minimum.
    The tile's own setMinimumSize overrides the layout, so a single QHBoxLayout
    was squeezed until every button lost its text (empty pills). Wrapping keeps
    each group at its size hint. At full width it is the old bar exactly.
    """

    def __init__(self, parent: QWidget | None = None, spacing: int = 0) -> None:
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self.setSpacing(spacing)
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item: QLayoutItem) -> None:  # type: ignore[override]
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:  # type: ignore[override]
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> QLayoutItem | None:  # type: ignore[override]
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._place(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect: QRect) -> None:  # type: ignore[override]
        super().setGeometry(rect)
        self._place(rect, apply=True)

    def sizeHint(self) -> QSize:
        gap = self.spacing()
        hints = [i.sizeHint() for i in self._items]
        width = sum(h.width() for h in hints) + gap * max(0, len(hints) - 1)
        return QSize(width, max((h.height() for h in hints), default=0))

    def minimumSize(self) -> QSize:
        hints = [i.sizeHint() for i in self._items]
        return QSize(
            max((h.width() for h in hints), default=0),
            max((h.height() for h in hints), default=0),
        )

    def _rows(self, width: int) -> list[list[QLayoutItem]]:
        gap = self.spacing()
        rows: list[list[QLayoutItem]] = []
        used = 0
        for item in self._items:
            if item.isEmpty():
                continue
            w = item.sizeHint().width()
            if rows and used + gap + w <= width:
                rows[-1].append(item)
                used += gap + w
            else:
                rows.append([item])
                used = w
        return rows

    def _place(self, rect: QRect, *, apply: bool) -> int:
        gap = self.spacing()
        y = rect.y()
        rows = self._rows(rect.width())
        for n, row in enumerate(rows):
            height = max(i.sizeHint().height() for i in row)
            spare = rect.width() - sum(i.sizeHint().width() for i in row)
            spare -= gap * (len(row) - 1)
            spare = max(0, spare)
            # The title group takes the spare width; a wrapped row sits right,
            # where those buttons sat in the one-row bar.
            grow = row[0] is self._items[0]
            x = rect.x() + (0 if grow else spare)
            for k, item in enumerate(row):
                w = item.sizeHint().width() + (spare if grow and k == 0 else 0)
                if apply:
                    item.setGeometry(QRect(x, y, w, height))
                x += w + gap
            y += height + (gap if n < len(rows) - 1 else 0)
        return y - rect.y()


def _group(*widgets: QWidget, stretch: QWidget | None = None) -> QWidget:
    box = QWidget()
    lay = QHBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(SPACE["gap"])
    for widget in widgets:
        lay.addWidget(widget, stretch=1 if widget is stretch else 0)
    return box


class CalendarMonthView(QWidget):
    cell_clicked = Signal(object)  # date
    event_clicked = Signal(object)  # CachedEvent
    task_clicked = Signal(object)  # dict

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("CalendarMonthView")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._anchor = date.today()
        self._events: list[CachedEvent] = []
        self._tasks: list[dict[str, Any]] = []
        self._hits: list[_Hit] = []

    def set_anchor(self, day: date) -> None:
        self._anchor = day
        self.update()

    def set_events(self, events: list[CachedEvent]) -> None:
        self._events = list(events)
        self.update()

    def set_tasks(self, tasks: list[dict[str, Any]]) -> None:
        self._tasks = list(tasks)
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(720, 520)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._hits = []
        bounds = self.rect().adjusted(0, 0, -1, -1)
        header_h = 22
        grid = QRect(bounds.x(), bounds.y() + header_h, bounds.width(), bounds.height() - header_h)
        cols, rows = 7, 6
        cw = max(1, grid.width() / cols)
        ch = max(1, grid.height() / rows)
        cells = month_cells(self._anchor.year, self._anchor.month)
        today = date.today()

        p.setPen(_c("text_dim"))
        font = p.font()
        font.setPixelSize(11)
        p.setFont(font)
        for i, label in enumerate(WEEKDAY_LABELS):
            cell = QRect(int(bounds.x() + i * cw), bounds.y(), int(cw), header_h)
            p.drawText(cell, Qt.AlignmentFlag.AlignCenter, label)

        for i, day in enumerate(cells):
            r = i // cols
            c = i % cols
            rect = QRect(
                int(grid.x() + c * cw),
                int(grid.y() + r * ch),
                int(cw) - SPACE["hair"],
                int(ch) - SPACE["hair"],
            )
            self._hits.append(_Hit(rect, "cell", day))
            in_month = day.month == self._anchor.month
            p.setPen(QPen(_c("hairline"), 1))
            p.setBrush(_c("inset") if in_month else QColor(0, 0, 0, 0))
            p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 6, 6)
            if day == today:
                p.setPen(QPen(_c("accent"), 1))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(rect.adjusted(2, 2, -2, -2), 6, 6)

            inset = SPACE["gap"]
            num = QRect(
                rect.x() + inset,
                rect.y() + SPACE["micro"],
                rect.width() - inset * 2,
                16,
            )
            p.setPen(_c("text") if in_month else _c("dim"))
            font = p.font()
            font.setPixelSize(12)
            p.setFont(font)
            p.drawText(
                num,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                str(day.day),
            )

            y = num.bottom() + SPACE["hair"]
            day_events = events_on_day(self._events, day)
            shown = day_events[:MONTH_EVENT_CAP]
            for ev in shown:
                chip = QRect(rect.x() + inset, y, rect.width() - inset * 2, 16)
                if chip.bottom() > rect.bottom() - SPACE["hair"]:
                    break
                self._paint_chip(
                    p,
                    chip,
                    format_event_time(ev),
                    ev.summary,
                    all_day=ev.all_day,
                    sync_state=ev.sync_state,
                )
                self._hits.append(_Hit(chip, "event", ev))
                y += 16 + SPACE["hair"]
            leftover = len(day_events) - len(shown)
            if leftover > 0:
                chip = QRect(rect.x() + inset, y, rect.width() - inset * 2, 14)
                if chip.bottom() <= rect.bottom() - SPACE["hair"]:
                    self._paint_chip(p, chip, "", leftover_label(leftover))
                    self._hits.append(_Hit(chip, "more", day))
                    y += 14 + SPACE["hair"]
            for task in tasks_due_on_day(self._tasks, day)[:2]:
                chip = QRect(rect.x() + inset, y, rect.width() - inset * 2, 14)
                if chip.bottom() > rect.bottom() - SPACE["hair"]:
                    break
                title = str(task.get("title") or "task")
                self._paint_chip(p, chip, "due", title, task=True)
                self._hits.append(_Hit(chip, "task", task))
                y += 14 + SPACE["hair"]
        p.end()

    def _paint_chip(
        self,
        p: QPainter,
        rect: QRect,
        when: str,
        title: str,
        *,
        all_day: bool = False,
        task: bool = False,
        sync_state: str = "",
    ) -> None:
        path = QPainterPath()
        path.addRoundedRect(QRectF(rect), 4, 4)
        fill = _c("card_fill") if not all_day else _c("raised")
        if task:
            fill = _c("chip")
        if sync_state == "failed":
            fill = _c("chip")
        p.fillPath(path, fill)
        if sync_state == "pending":
            p.setPen(QPen(_c("accent"), 1))
        else:
            p.setPen(QPen(_c("hairline_mid" if task else "edge"), 1))
        p.drawPath(path)
        p.setPen(_c("text_dim") if task else _c("accent2"))
        font = p.font()
        font.setPixelSize(10)
        p.setFont(font)
        mark = sync_chip_mark(sync_state)
        label = f"{when}  {title}{mark}" if when else f"{title}{mark}"
        p.drawText(
            rect.adjusted(5, 0, -4, 0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            label,
        )

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        pos = event.position().toPoint()
        # Prefer chips over the cell they sit in.
        for hit in reversed(self._hits):
            if not hit.rect.contains(pos):
                continue
            if hit.kind == "event":
                self.event_clicked.emit(hit.payload)
                return
            if hit.kind == "task":
                self.task_clicked.emit(hit.payload)
                return
            if hit.kind in {"cell", "more"}:
                self.cell_clicked.emit(hit.payload)
                return


class CalendarWeekView(QWidget):
    slot_clicked = Signal(object, int)  # date, hour
    event_clicked = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("CalendarWeekView")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._anchor = date.today()
        self._events: list[CachedEvent] = []
        self._hits: list[_Hit] = []

    def set_anchor(self, day: date) -> None:
        self._anchor = day
        self.update()

    def set_events(self, events: list[CachedEvent]) -> None:
        self._events = list(events)
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._hits = []
        days = week_cells(self._anchor)
        hours = _HOUR_END - _HOUR_START
        gutter = 44
        header_h = 28
        bounds = self.rect().adjusted(0, 0, -1, -1)
        body = QRect(
            bounds.x() + gutter,
            bounds.y() + header_h,
            bounds.width() - gutter,
            bounds.height() - header_h,
        )
        cw = max(1, body.width() / 7)
        ch = max(1, body.height() / hours)
        today = date.today()

        p.setPen(_c("text_dim"))
        font = p.font()
        font.setPixelSize(11)
        p.setFont(font)
        for i, day in enumerate(days):
            head = QRect(int(body.x() + i * cw), bounds.y(), int(cw), header_h)
            label = day.strftime("%a %d").lower()
            p.setPen(_c("accent") if day == today else _c("text_dim"))
            p.drawText(head, Qt.AlignmentFlag.AlignCenter, label)

        p.setPen(_c("dim"))
        font.setPixelSize(10)
        p.setFont(font)
        for h in range(hours):
            hour = _HOUR_START + h
            stamp = datetime(2000, 1, 1, hour).strftime("%I %p").lstrip("0").lower()
            label = QRect(bounds.x(), int(body.y() + h * ch), gutter - 4, int(ch))
            p.drawText(label, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop, stamp)
            y = int(body.y() + h * ch)
            p.setPen(QPen(_c("hairline"), 1))
            p.drawLine(body.x(), y, body.right(), y)

        for i, day in enumerate(days):
            x = int(body.x() + i * cw)
            p.setPen(QPen(_c("hairline"), 1))
            p.drawLine(x, body.y(), x, body.bottom())
            for h in range(hours):
                slot = QRect(x, int(body.y() + h * ch), int(cw) - 1, int(ch))
                self._hits.append(_Hit(slot, "slot", (day, _HOUR_START + h)))
            for ev in events_on_day(self._events, day):
                rect = self._event_rect(ev, day, x, int(cw) - 2, body, ch)
                if rect is None:
                    continue
                self._hits.append(_Hit(rect, "event", ev))
                path = QPainterPath()
                path.addRoundedRect(QRectF(rect), 4, 4)
                p.fillPath(path, _c("raised"))
                p.setPen(QPen(_c("edge"), 1))
                p.drawPath(path)
                p.setPen(_c("accent2"))
                font.setPixelSize(10)
                p.setFont(font)
                p.drawText(
                    rect.adjusted(5, 2, -4, -2),
                    Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft,
                    f"{format_event_time(ev)}  {ev.summary}",
                )
        p.end()

    def _event_rect(
        self,
        ev: CachedEvent,
        day: date,
        x: int,
        width: int,
        body: QRect,
        ch: float,
    ) -> QRect | None:
        if ev.all_day:
            return QRect(x + 2, body.y() + 2, width - 4, 16)
        start = ev.starts_at.astimezone() if ev.starts_at.tzinfo else ev.starts_at
        end = ev.ends_at or (ev.starts_at + timedelta(hours=1))
        end = end.astimezone() if end.tzinfo else end
        if start.date() != day and not event_spans_day(ev, day):
            return None
        start_h = start.hour + start.minute / 60
        end_h = end.hour + end.minute / 60
        if start.date() < day:
            start_h = _HOUR_START
        if end.date() > day:
            end_h = _HOUR_END
        top = body.y() + (start_h - _HOUR_START) * ch
        height = max(16.0, (end_h - start_h) * ch)
        return QRect(x + 2, int(top), width - 4, int(height))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        pos = event.position().toPoint()
        for hit in reversed(self._hits):
            if not hit.rect.contains(pos):
                continue
            if hit.kind == "event":
                self.event_clicked.emit(hit.payload)
                return
            if hit.kind == "slot":
                day, hour = hit.payload
                self.slot_clicked.emit(day, hour)
                return


class CalendarDayView(CalendarWeekView):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("CalendarDayView")

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._hits = []
        day = self._anchor
        hours = _HOUR_END - _HOUR_START
        gutter = 52
        bounds = self.rect().adjusted(0, 0, -1, -1)
        body = QRect(
            bounds.x() + gutter,
            bounds.y() + 8,
            bounds.width() - gutter,
            bounds.height() - 16,
        )
        ch = max(1, body.height() / hours)
        p.setPen(_c("dim"))
        font = p.font()
        font.setPixelSize(10)
        p.setFont(font)
        for h in range(hours):
            hour = _HOUR_START + h
            stamp = datetime(2000, 1, 1, hour).strftime("%I:%M %p").lstrip("0").lower()
            label = QRect(bounds.x(), int(body.y() + h * ch), gutter - 6, int(ch))
            p.drawText(label, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop, stamp)
            y = int(body.y() + h * ch)
            p.setPen(QPen(_c("hairline"), 1))
            p.drawLine(body.x(), y, body.right(), y)
            slot = QRect(body.x(), y, body.width(), int(ch))
            self._hits.append(_Hit(slot, "slot", (day, hour)))
        for ev in events_on_day(self._events, day):
            rect = self._event_rect(ev, day, body.x() + 4, body.width() - 12, body, ch)
            if rect is None:
                continue
            self._hits.append(_Hit(rect, "event", ev))
            path = QPainterPath()
            path.addRoundedRect(QRectF(rect), 5, 5)
            p.fillPath(path, _c("raised"))
            p.setPen(QPen(_c("edge_mid"), 1))
            p.drawPath(path)
            p.setPen(_c("accent2"))
            font.setPixelSize(12)
            p.setFont(font)
            p.drawText(
                rect.adjusted(8, 4, -6, -4),
                Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft,
                f"{format_event_time(ev)}\n{ev.summary}",
            )
        p.end()


class CalendarAgendaView(QWidget):
    event_clicked = Signal(object)
    empty_day_clicked = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("CalendarAgendaView")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.list = QListWidget()
        self.list.setObjectName("CalendarAgendaList")
        self.list.itemActivated.connect(self._on_item)
        layout.addWidget(self.list)
        self._events: list[CachedEvent] = []
        self._anchor = date.today()

    def set_anchor(self, day: date) -> None:
        self._anchor = day
        self._rebuild()

    def set_events(self, events: list[CachedEvent]) -> None:
        self._events = list(events)
        self._rebuild()

    def _rebuild(self) -> None:
        self.list.clear()
        start = self._anchor
        finish = start + timedelta(days=21)
        rows = [
            ev
            for ev in self._events
            if ev.starts_at.date() <= finish and (ev.ends_at or ev.starts_at).date() >= start
        ]
        rows.sort(key=lambda ev: (ev.starts_at, ev.summary.lower()))
        if not rows:
            item = QListWidgetItem("nothing on the calendar in this stretch")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.list.addItem(item)
            return
        last_day: date | None = None
        for ev in rows:
            day = ev.starts_at.date()
            if day != last_day:
                heading = QListWidgetItem(day.strftime("%A, %d %B").lower())
                heading.setFlags(Qt.ItemFlag.NoItemFlags)
                heading.setData(Qt.ItemDataRole.UserRole, None)
                self.list.addItem(heading)
                last_day = day
            line = QListWidgetItem(f"{format_event_time(ev)}  {ev.summary}")
            line.setData(Qt.ItemDataRole.UserRole, ev)
            self.list.addItem(line)

    def _on_item(self, item: QListWidgetItem) -> None:
        payload = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(payload, CachedEvent):
            self.event_clicked.emit(payload)
