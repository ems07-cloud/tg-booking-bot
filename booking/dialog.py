"""Диалог с клиентом и администратором — без Telegram.

Dialog.handle(пользователь, имя, данные_кнопки) возвращает Reply: текст и кнопки.
bot.py только превращает Reply в сообщение aiogram, поэтому весь диалог проверяется тестами.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from .core import Booking, BookingError, Salon, SlotTaken

WD = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
MONTHS = ["янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]
STAMP = "%Y%m%d%H%M"


def day_label(d: date) -> str:
    return f"{WD[d.weekday()]} {d.day} {MONTHS[d.month - 1]}"


def when(dt: datetime) -> str:
    return f"{day_label(dt.date())}, {dt:%H:%M}"


@dataclass
class Reply:
    text: str
    buttons: list = field(default_factory=list)   # строки кнопок: [[(подпись, данные), ...], ...]
    file: str | None = None                       # путь к файлу, если надо отправить документ
    notify: list = field(default_factory=list)    # [(id клиента, текст)] — кого предупредить


def reminder_text(salon: Salon, b: Booking, kind: str) -> str:
    s, m = salon.services[b.service_id], salon.masters[b.master_id]
    lead = "Напоминаем: завтра" if kind == "24h" else "Напоминаем: уже через 2 часа"
    return f"{lead} запись — {s.name}, мастер {m.name}, {when(b.start)}.\nЕсли планы изменились — отмените или перенесите в разделе «Мои записи»."


class Dialog:
    def __init__(self, salon: Salon, admin_ids=(), export_dir="."):
        self.salon, self.admin_ids, self.export_dir = salon, set(admin_ids), Path(export_dir)

    def handle(self, user_id: int, name: str, data: str) -> Reply:
        cmd, *a = data.split(":")
        try:
            return getattr(self, "_" + cmd)(user_id, name, *a)
        except SlotTaken:
            return Reply("Это время только что заняли. Выберите другое.", [[("Другое время", "menu")]])
        except BookingError as e:
            return Reply(str(e), [[("В начало", "menu")]])

    # ----- клиент -----
    def _menu(self, uid, name, *_):
        rows = [[("Записаться", "svc")], [("Мои записи", "my")]]
        if uid in self.admin_ids:
            rows.append([("Администратор", "adm")])
        return Reply(f"Здравствуйте, {name}! Это бот записи салона «Лотос». Чем помочь?", rows)

    def _svc(self, uid, name):
        rows = [[(f"{s.name} — {s.minutes} мин, {s.price} ₽", f"pick:{s.id}")] for s in self.salon.services.values()]
        return Reply("Выберите услугу:", rows)

    def _pick(self, uid, name, sid):
        rows = [[(m.name, f"mst:{sid}:{m.id}")] for m in self.salon.masters.values() if int(sid) in m.service_ids]
        return Reply("Выберите мастера:", rows)

    def _days(self, text, days, make):
        if not days:
            return Reply("Свободного времени на ближайшие дни нет.", [[("В начало", "menu")]])
        cells = [(day_label(d), make(d)) for d in days]
        return Reply(text, [cells[i:i + 3] for i in range(0, len(cells), 3)])

    def _mst(self, uid, name, sid, mid):
        days = self.salon.free_days(int(mid), int(sid))
        return self._days("Выберите день:", days, lambda d: f"day:{sid}:{mid}:{d.isoformat()}")

    def _slots(self, text, slots, make):
        cells = [(f"{t:%H:%M}", make(t)) for t in slots]
        return Reply(text, [cells[i:i + 4] for i in range(0, len(cells), 4)])

    def _day(self, uid, name, sid, mid, d):
        slots = self.salon.free_slots(int(mid), int(sid), date.fromisoformat(d))
        return self._slots(f"Свободное время, {day_label(date.fromisoformat(d))}:", slots,
                           lambda t: f"slot:{sid}:{mid}:{t.strftime(STAMP)}")

    def _slot(self, uid, name, sid, mid, stamp):
        s, m, t = self.salon.services[int(sid)], self.salon.masters[int(mid)], datetime.strptime(stamp, STAMP)
        end = t + timedelta(minutes=s.minutes)
        return Reply(f"Проверьте запись:\n{s.name} ({s.minutes} мин, {s.price} ₽)\nМастер: {m.name}\n"
                     f"{when(t)}–{end:%H:%M}", [[("Подтвердить", f"ok:{sid}:{mid}:{stamp}")],
                                                 [("Другое время", "menu")]])

    def _ok(self, uid, name, sid, mid, stamp):
        b = self.salon.book(uid, name, int(mid), int(sid), datetime.strptime(stamp, STAMP))
        return Reply(f"Готово, запись №{b.id} подтверждена: {self.salon.services[b.service_id].name}, "
                     f"{self.salon.masters[b.master_id].name}, {when(b.start)}.\n"
                     f"Напомню за сутки и за 2 часа. Отменить или перенести можно не позже чем за "
                     f"{self.salon.cancel_hours} ч до визита.", [[("Мои записи", "my")]])

    def _my(self, uid, name):
        items = self.salon.my_bookings(uid)
        if not items:
            return Reply("У вас нет предстоящих записей.", [[("Записаться", "svc")]])
        lines, rows = [], []
        for b in items:
            lines.append(f"№{b.id} — {self.salon.services[b.service_id].name}, "
                         f"{self.salon.masters[b.master_id].name}, {when(b.start)}")
            rows.append([(f"Перенести №{b.id}", f"mv:{b.id}"), (f"Отменить №{b.id}", f"cx:{b.id}")])
        return Reply("Ваши записи:\n" + "\n".join(lines), rows)

    def _mine(self, uid, bid) -> Booking:
        b = self.salon.get(int(bid))
        if b.client_id != uid:
            raise BookingError("Запись не найдена")
        return b

    def _cx(self, uid, name, bid):
        b = self._mine(uid, bid)
        return Reply(f"Отменить запись №{b.id} на {when(b.start)}?",
                     [[("Да, отменить", f"cxok:{b.id}"), ("Нет", "my")]])

    def _cxok(self, uid, name, bid):
        b = self.salon.cancel(int(bid), uid)
        return Reply(f"Запись №{b.id} отменена.", [[("Записаться снова", "svc")]])

    def _mv(self, uid, name, bid):
        b = self._mine(uid, bid)
        days = self.salon.free_days(b.master_id, b.service_id, ignore_id=b.id)
        return self._days(f"Куда перенести запись №{b.id}? Выберите день:", days, lambda d: f"mvday:{b.id}:{d.isoformat()}")

    def _mvday(self, uid, name, bid, d):
        b = self._mine(uid, bid)
        slots = self.salon.free_slots(b.master_id, b.service_id, date.fromisoformat(d), ignore_id=b.id)
        return self._slots("Выберите новое время:", slots, lambda t: f"mvok:{b.id}:{t.strftime(STAMP)}")

    def _mvok(self, uid, name, bid, stamp):
        b = self.salon.reschedule(int(bid), uid, datetime.strptime(stamp, STAMP))
        return Reply(f"Запись №{b.id} перенесена на {when(b.start)}. Напоминания отправлю заново.",
                     [[("Мои записи", "my")]])

    # ----- администратор -----
    def _admin_only(self, uid):
        if uid not in self.admin_ids:
            raise BookingError("Раздел доступен только администратору.")

    def _adm(self, uid, name, d=None):
        self._admin_only(uid)
        day = date.fromisoformat(d) if d else self.salon.clock().date()
        items = self.salon.schedule(day)
        lines = [f"{b.start:%H:%M}–{b.end:%H:%M}  {self.salon.masters[b.master_id].name}: "
                 f"{self.salon.services[b.service_id].name} — {b.client_name}" for b in items]
        text = f"Расписание, {day_label(day)}:\n" + ("\n".join(lines) if lines else "записей нет")
        prev, nxt = (day - timedelta(days=1)).isoformat(), (day + timedelta(days=1)).isoformat()
        return Reply(text, [[("← День", f"adm:{prev}"), ("День →", f"adm:{nxt}")],
                            [("Excel на неделю", f"xlsx:{day.isoformat()}"), ("Закрыть день", f"close:{day.isoformat()}")]])

    def _xlsx(self, uid, name, d):
        self._admin_only(uid)
        first = date.fromisoformat(d)
        path = self.export_dir / f"zapisi_{first.isoformat()}.xlsx"
        n = self.salon.export_xlsx(path, first, first + timedelta(days=6))
        return Reply(f"Выгрузка записей на 7 дней, начиная с {day_label(first)}: {n} шт.", file=str(path))

    def _close(self, uid, name, d):
        self._admin_only(uid)
        day = date.fromisoformat(d)
        hit = self.salon.close_day(day)
        note = [(b.client_id, f"Извините, салон закрыт {day_label(day)}: запись №{b.id} отменена. "
                              f"Запишитесь на другой день.") for b in hit]
        return Reply(f"День {day_label(day)} закрыт. Отменено записей: {len(hit)}, клиентам отправлены уведомления.",
                     [[("Расписание", f"adm:{d}")]], notify=note)
