"""Демонстрация без Telegram: клиентка записывается, приходит напоминание, администратор смотрит день
и выгружает Excel. Все ответы — настоящие, из кода бота; время «сейчас» подставлено.

Запуск:  python demo.py
"""
import sys
from datetime import date, datetime, timedelta

from booking.dialog import Dialog, reminder_text
from booking.sample import make_salon

ADMIN, CLIENT = 900001, 1001
DAY = date(2026, 12, 2)


class FakeClock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


def build(db_path=":memory:", export_dir="."):
    clock = FakeClock(datetime(2026, 12, 1, 12, 10))
    salon = make_salon(db_path, clock)
    at = lambda h, m=0, d=DAY: datetime(d.year, d.month, d.day, h, m)
    seed = [(2001, "Ольга", 1, 1, at(11)), (2002, "Дмитрий", 1, 1, at(15)), (2003, "Светлана", 1, 3, at(17)),
            (2004, "Екатерина", 2, 2, at(11)), (2005, "Наталья", 3, 2, at(10)), (2006, "Павел", 3, 1, at(9)),
            (2007, "Игорь", 2, 2, at(13)), (2008, "Вера", 3, 1, at(14, 30)),
            (2009, "Максим", 1, 1, at(12, 0, DAY + timedelta(days=1)))]
    for cid, name, mid, sid, start in seed:
        salon.book(cid, name, mid, sid, start)
    return salon, clock, Dialog(salon, [ADMIN], export_dir)


def scenario(dialog, clock):
    """Возвращает ленту: ('user', текст) | ('bot', Reply) | ('note', текст)."""
    feed, last = [], None

    def tap(uid, name, data):
        nonlocal last
        label = "/start" if data == "menu" else next(t for row in last.buttons for t, d in row if d == data)
        feed.append(("user", label))
        last = dialog.handle(uid, name, data)
        feed.append(("bot", last))

    for data in ["menu", "svc", "pick:1", "mst:1:1", "day:1:1:2026-12-02", "slot:1:1:202612021600",
                 "ok:1:1:202612021600"]:
        tap(CLIENT, "Алина", data)
    salon = dialog.salon
    clock.now = datetime(2026, 12, 1, 16, 5)
    feed.append(("note", "Наступило 1 декабря, 16:05 — подошёл срок напоминания"))
    for b, kind in salon.due_reminders():
        if b.client_id == CLIENT:
            feed.append(("bot", type(last)(reminder_text(salon, b, kind))))
        salon.mark_sent(b.id, kind)
    tap(CLIENT, "Алина", "my")
    return feed


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    salon, clock, dialog = build()
    for who, item in scenario(dialog, clock):
        if who == "note":
            print(f"\n--- {item} ---")
        elif who == "user":
            print(f"\n[клиент нажал] {item}")
        else:
            print(f"[бот] {item.text}")
            for row in item.buttons:
                print("      " + "  ".join(f"[{t}]" for t, _ in row))
    print("\n=== Администратор ===")
    clock.now = datetime(2026, 12, 1, 18, 0)
    print(dialog.handle(ADMIN, "Админ", f"adm:{DAY.isoformat()}").text)
    r = dialog.handle(ADMIN, "Админ", f"xlsx:{DAY.isoformat()}")
    print(r.text, "->", r.file)
