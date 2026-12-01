"""Логика записи на услуги. Telegram здесь не нужен: класс Salon работает с SQLite."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Callable

FMT = "%Y-%m-%d %H:%M"


class BookingError(Exception):
    pass


class SlotTaken(BookingError):
    """Время уже занято другой записью."""


class SlotUnavailable(BookingError):
    """Время прошло, вне рабочих часов, на перерыве или день закрыт."""


class TooLateToChange(BookingError):
    """Отменять и переносить можно не позже чем за N часов."""


class NotFound(BookingError):
    pass


@dataclass(frozen=True)
class Service:
    id: int
    name: str
    minutes: int
    price: int


@dataclass(frozen=True)
class Master:
    id: int
    name: str
    service_ids: tuple
    hours: dict          # день недели (0 = понедельник) -> (начало, конец); нет ключа = выходной
    breaks: tuple = ()   # перерывы каждый рабочий день: ((с, до), ...)


@dataclass
class Booking:
    id: int
    client_id: int
    client_name: str
    master_id: int
    service_id: int
    start: datetime
    end: datetime
    status: str


def _booking(row) -> Booking:
    return Booking(row["id"], row["client_id"], row["client_name"], row["master_id"], row["service_id"],
                   datetime.strptime(row["start"], FMT), datetime.strptime(row["end"], FMT), row["status"])


class Salon:
    EXPORT_HEADER = ["№", "Дата", "Начало", "Конец", "Мастер", "Услуга", "Клиент", "Цена, ₽"]

    def __init__(self, db_path, services, masters, clock: Callable[[], datetime] = datetime.now,
                 cancel_hours: int = 3, step_minutes: int = 30, horizon_days: int = 14):
        self.services = {s.id: s for s in services}
        self.masters = {m.id: m for m in masters}
        self.clock, self.cancel_hours = clock, cancel_hours
        self.step, self.horizon = timedelta(minutes=step_minutes), horizon_days
        # isolation_level=None: транзакциями управляем сами (BEGIN IMMEDIATE)
        self.db = sqlite3.connect(str(db_path), isolation_level=None, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS bookings(
              id INTEGER PRIMARY KEY AUTOINCREMENT, client_id INTEGER NOT NULL, client_name TEXT NOT NULL,
              master_id INTEGER NOT NULL, service_id INTEGER NOT NULL,
              start TEXT NOT NULL, end TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active');
            CREATE INDEX IF NOT EXISTS ix_master_start ON bookings(master_id, start);
            CREATE TABLE IF NOT EXISTS closed_days(day TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS reminders(booking_id INTEGER, kind TEXT, PRIMARY KEY(booking_id, kind));
        """)

    @contextmanager
    def _tx(self):
        self.db.execute("BEGIN IMMEDIATE")  # другие писатели ждут до конца проверки и вставки
        try:
            yield
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    # ---------- свободное время ----------
    def _grid(self, master: Master, service: Service, day: date):
        """Все начала, которые помещаются в рабочие часы и не задевают перерыв."""
        if day.weekday() not in master.hours:
            return
        open_, close = master.hours[day.weekday()]
        t, end_of_day = datetime.combine(day, open_), datetime.combine(day, close)
        length = timedelta(minutes=service.minutes)
        while t + length <= end_of_day:
            if not any(t < datetime.combine(day, b1) and t + length > datetime.combine(day, b0)
                       for b0, b1 in master.breaks):
                yield t
            t += self.step

    def _is_closed(self, day: date) -> bool:
        return self.db.execute("SELECT 1 FROM closed_days WHERE day=?", (day.isoformat(),)).fetchone() is not None

    def _busy(self, master_id: int, start: datetime, end: datetime, ignore_id: int = 0) -> bool:
        return self.db.execute(
            "SELECT 1 FROM bookings WHERE master_id=? AND status='active' AND start<? AND end>? AND id!=?",
            (master_id, end.strftime(FMT), start.strftime(FMT), ignore_id)).fetchone() is not None

    def free_slots(self, master_id: int, service_id: int, day: date, ignore_id: int = 0) -> list:
        master, service = self.masters[master_id], self.services[service_id]
        if service_id not in master.service_ids or self._is_closed(day):
            return []
        now, length = self.clock(), timedelta(minutes=service.minutes)
        return [t for t in self._grid(master, service, day)
                if t > now and not self._busy(master_id, t, t + length, ignore_id)]

    def free_days(self, master_id: int, service_id: int, limit: int = 7, ignore_id: int = 0) -> list:
        today, days = self.clock().date(), []
        for i in range(self.horizon + 1):
            d = today + timedelta(days=i)
            if self.free_slots(master_id, service_id, d, ignore_id):
                days.append(d)
            if len(days) == limit:
                break
        return days

    # ---------- запись, перенос, отмена ----------
    def _check(self, master_id, service_id, start, ignore_id=0):
        master, service = self.masters.get(master_id), self.services.get(service_id)
        if not master or not service or service_id not in master.service_ids:
            raise SlotUnavailable("Мастер не оказывает эту услугу")
        now = self.clock()
        if start <= now:
            raise SlotUnavailable("Это время уже прошло")
        if start.date() > now.date() + timedelta(days=self.horizon):
            raise SlotUnavailable("Запись открыта только на ближайшие дни")
        if self._is_closed(start.date()):
            raise SlotUnavailable("В этот день салон закрыт")
        if start not in set(self._grid(master, service, start.date())):
            raise SlotUnavailable("Мастер в это время не работает")
        end = start + timedelta(minutes=service.minutes)
        if self._busy(master_id, start, end, ignore_id):
            raise SlotTaken("Это время уже занято")
        return end

    def book(self, client_id: int, client_name: str, master_id: int, service_id: int, start: datetime) -> Booking:
        with self._tx():
            end = self._check(master_id, service_id, start)
            cur = self.db.execute(
                "INSERT INTO bookings(client_id,client_name,master_id,service_id,start,end) VALUES(?,?,?,?,?,?)",
                (client_id, client_name, master_id, service_id, start.strftime(FMT), end.strftime(FMT)))
        return self.get(cur.lastrowid)

    def get(self, booking_id: int) -> Booking:
        row = self.db.execute("SELECT * FROM bookings WHERE id=?", (booking_id,)).fetchone()
        if not row:
            raise NotFound("Запись не найдена")
        return _booking(row)

    def my_bookings(self, client_id: int) -> list:
        rows = self.db.execute("SELECT * FROM bookings WHERE client_id=? AND status='active' AND end>? "
                               "ORDER BY start", (client_id, self.clock().strftime(FMT))).fetchall()
        return [_booking(r) for r in rows]

    def _own_changeable(self, booking_id: int, client_id: int) -> Booking:
        b = self.get(booking_id)
        if b.client_id != client_id or b.status != "active":
            raise NotFound("Запись не найдена")
        if b.start - self.clock() < timedelta(hours=self.cancel_hours):
            raise TooLateToChange(f"Отменить или перенести можно не позже чем за {self.cancel_hours} ч до визита")
        return b

    def cancel(self, booking_id: int, client_id: int) -> Booking:
        with self._tx():
            b = self._own_changeable(booking_id, client_id)
            self.db.execute("UPDATE bookings SET status='cancelled' WHERE id=?", (b.id,))
        return self.get(b.id)

    def reschedule(self, booking_id: int, client_id: int, new_start: datetime) -> Booking:
        with self._tx():
            b = self._own_changeable(booking_id, client_id)
            end = self._check(b.master_id, b.service_id, new_start, ignore_id=b.id)  # ошибка = старая запись цела
            self.db.execute("UPDATE bookings SET start=?, end=? WHERE id=?",
                            (new_start.strftime(FMT), end.strftime(FMT), b.id))
            self.db.execute("DELETE FROM reminders WHERE booking_id=?", (b.id,))
        return self.get(b.id)

    # ---------- напоминания ----------
    def due_reminders(self, now: datetime | None = None) -> list:
        """Что пора отправить прямо сейчас: [(запись, '24h' | '2h')]. Время можно подставить."""
        now = now or self.clock()
        out = []
        for row in self.db.execute("SELECT * FROM bookings WHERE status='active' AND start>?",
                                   (now.strftime(FMT),)).fetchall():
            b = _booking(row)
            left = b.start - now
            kind = "2h" if left <= timedelta(hours=2) else "24h" if left <= timedelta(hours=24) else None
            if kind and not self.db.execute("SELECT 1 FROM reminders WHERE booking_id=? AND kind=?",
                                            (b.id, kind)).fetchone():
                out.append((b, kind))
        return out

    def mark_sent(self, booking_id: int, kind: str) -> None:
        self.db.execute("INSERT OR IGNORE INTO reminders VALUES(?,?)", (booking_id, kind))

    # ---------- администратор ----------
    def schedule(self, day: date) -> list:
        rows = self.db.execute("SELECT * FROM bookings WHERE status='active' AND substr(start,1,10)=? "
                               "ORDER BY start, master_id", (day.isoformat(),)).fetchall()
        return [_booking(r) for r in rows]

    def close_day(self, day: date) -> list:
        """Закрывает день, отменяет записи на него и возвращает их — чтобы предупредить клиентов."""
        with self._tx():
            hit = self.schedule(day)
            self.db.execute("INSERT OR IGNORE INTO closed_days VALUES(?)", (day.isoformat(),))
            self.db.execute("UPDATE bookings SET status='cancelled' WHERE status='active' AND substr(start,1,10)=?",
                            (day.isoformat(),))
        return hit

    def export_rows(self, first: date, last: date) -> list:
        rows = self.db.execute("SELECT * FROM bookings WHERE status='active' AND substr(start,1,10) BETWEEN ? AND ? "
                               "ORDER BY start, master_id", (first.isoformat(), last.isoformat())).fetchall()
        out = []
        for b in map(_booking, rows):
            out.append([b.id, b.start.strftime("%d.%m.%Y"), b.start.strftime("%H:%M"), b.end.strftime("%H:%M"),
                        self.masters[b.master_id].name, self.services[b.service_id].name, b.client_name,
                        self.services[b.service_id].price])
        return out

    def export_xlsx(self, path, first: date, last: date) -> int:
        from openpyxl import Workbook
        from openpyxl.styles import Font
        wb = Workbook()
        ws = wb.active
        ws.title = "Записи"
        ws.append(self.EXPORT_HEADER)
        for cell in ws[1]:
            cell.font = Font(bold=True)
        rows = self.export_rows(first, last)
        for r in rows:
            ws.append(r)
        ws.append(["", "", "", "", "", "", "Итого", sum(r[7] for r in rows)])
        for col, width in zip("ABCDEFGH", (5, 12, 9, 9, 12, 16, 16, 10)):
            ws.column_dimensions[col].width = width
        wb.save(str(path))
        return len(rows)
