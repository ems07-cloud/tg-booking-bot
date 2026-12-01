import threading
from datetime import date, datetime, timedelta

import pytest

from booking.core import NotFound, Salon, SlotTaken, SlotUnavailable, TooLateToChange
from booking.dialog import Dialog, reminder_text
from booking.sample import MASTERS, SERVICES, make_salon

DAY = date(2026, 12, 2)  # среда
ANNA, MARIA = 1, 2
CUT, MANI, COLOR = 1, 2, 3


def at(h, m=0, d=DAY):
    return datetime(d.year, d.month, d.day, h, m)


class Clock:
    now = datetime(2026, 12, 1, 12, 0)

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def salon(clock):
    return make_salon(":memory:", clock)


def test_slots_skip_break_and_fit_duration(salon):
    slots = salon.free_slots(ANNA, CUT, DAY)
    assert at(10) in slots and at(13) in slots
    assert at(13, 30) not in slots and at(14) not in slots      # перерыв 14:00–15:00
    assert at(19) in slots and at(19, 30) not in slots          # 60 минут до 20:00
    long = salon.free_slots(ANNA, COLOR, DAY)                    # 150 минут
    assert at(12) not in long and at(11, 30) in long and at(17, 30) in long and at(18) not in long


def test_past_time_not_offered(salon, clock):
    clock.now = at(12, 15)
    slots = salon.free_slots(ANNA, CUT, DAY)
    assert min(slots) == at(12, 30)


def test_master_day_off_and_wrong_service(salon):
    sunday = date(2026, 12, 6)
    assert salon.free_slots(ANNA, CUT, sunday) == []            # Анна не работает в воскресенье
    assert salon.free_slots(MARIA, CUT, DAY) == []              # Мария стрижку не делает


def test_double_booking_refused(salon):
    salon.book(1, "Алина", ANNA, CUT, at(11))
    with pytest.raises(SlotTaken):
        salon.book(2, "Борис", ANNA, CUT, at(11))
    assert salon.book(2, "Борис", 3, CUT, at(11)).master_id == 3   # у другого мастера время свободно


def test_overlap_by_duration_refused(salon):
    salon.book(1, "Алина", ANNA, COLOR, at(11))                  # 11:00–13:30
    for start in (at(10, 30), at(12, 30), at(13)):
        with pytest.raises(SlotTaken):
            salon.book(2, "Борис", ANNA, CUT, start)
    assert at(10) in salon.free_slots(ANNA, CUT, DAY)            # вплотную до — можно
    assert at(11, 30) not in salon.free_slots(ANNA, CUT, DAY)


def test_unavailable_times_refused(salon, clock):
    with pytest.raises(SlotUnavailable):
        salon.book(1, "А", ANNA, CUT, at(14))                    # перерыв
    with pytest.raises(SlotUnavailable):
        salon.book(1, "А", ANNA, CUT, at(21))                    # после закрытия
    with pytest.raises(SlotUnavailable):
        salon.book(1, "А", ANNA, CUT, datetime(2026, 12, 1, 11))  # уже прошло
    with pytest.raises(SlotUnavailable):
        salon.book(1, "А", ANNA, CUT, at(10, 15))                # не по сетке 30 минут
    with pytest.raises(SlotUnavailable):
        salon.book(1, "А", MARIA, CUT, at(12))                   # услуга не её


def test_race_two_connections_only_one_wins(tmp_path):
    db, clock = tmp_path / "b.sqlite3", Clock()
    make_salon(db, clock)
    results, gate = [], threading.Barrier(6)

    def worker(i):
        s = make_salon(db, clock)
        gate.wait()
        try:
            s.book(i, f"Клиент{i}", ANNA, CUT, at(12))
            results.append("ok")
        except SlotTaken:
            results.append("taken")

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == ["ok"] + ["taken"] * 5


def test_cancel_frees_slot_and_checks_deadline(salon, clock):
    b = salon.book(1, "Алина", ANNA, CUT, at(12))
    clock.now = at(8, 59)                                        # до визита 3 ч 1 мин
    salon.cancel(b.id, 1)
    assert at(12) in salon.free_slots(ANNA, CUT, DAY)
    b2 = salon.book(1, "Алина", ANNA, CUT, at(12))
    clock.now = at(9, 30)                                        # осталось 2,5 ч
    with pytest.raises(TooLateToChange):
        salon.cancel(b2.id, 1)


def test_stranger_cannot_cancel(salon):
    b = salon.book(1, "Алина", ANNA, CUT, at(12))
    with pytest.raises(NotFound):
        salon.cancel(b.id, 2)


def test_reschedule_moves_and_failure_keeps_old(salon):
    b = salon.book(1, "Алина", ANNA, CUT, at(12))
    salon.book(2, "Борис", ANNA, CUT, at(16))
    with pytest.raises(SlotTaken):
        salon.reschedule(b.id, 1, at(16))
    assert salon.get(b.id).start == at(12)                       # старая запись цела
    moved = salon.reschedule(b.id, 1, at(10))
    assert moved.start == at(10) and at(12) in salon.free_slots(ANNA, CUT, DAY)


def test_reschedule_can_overlap_itself(salon):
    b = salon.book(1, "Алина", ANNA, COLOR, at(11))
    assert salon.reschedule(b.id, 1, at(11, 30)).start == at(11, 30)


def test_reminders_24h_then_2h_not_twice(salon, clock):
    b = salon.book(1, "Алина", ANNA, CUT, at(16))
    assert salon.due_reminders(at(15) - timedelta(days=1) - timedelta(minutes=1)) == []
    due = salon.due_reminders(at(16) - timedelta(hours=23))
    assert [(x.id, k) for x, k in due] == [(b.id, "24h")]
    salon.mark_sent(b.id, "24h")
    assert salon.due_reminders(at(16) - timedelta(hours=23)) == []
    assert [k for _, k in salon.due_reminders(at(14))] == ["2h"]
    salon.mark_sent(b.id, "2h")
    assert salon.due_reminders(at(15)) == []
    assert salon.due_reminders(at(16, 1)) == []                  # после начала напоминать поздно


def test_late_booking_gets_only_2h_reminder(salon, clock):
    clock.now = at(10)
    b = salon.book(1, "Алина", ANNA, CUT, at(11, 30))
    assert [k for _, k in salon.due_reminders()] == ["2h"]
    assert "завтра" in reminder_text(salon, b, "24h") and "через 2 часа" in reminder_text(salon, b, "2h")


def test_close_day_cancels_and_blocks(salon):
    b = salon.book(1, "Алина", ANNA, CUT, at(12))
    hit = salon.close_day(DAY)
    assert [x.id for x in hit] == [b.id] and salon.get(b.id).status == "cancelled"
    assert salon.free_slots(ANNA, CUT, DAY) == []
    with pytest.raises(SlotUnavailable):
        salon.book(2, "Борис", ANNA, CUT, at(12))


def test_export_xlsx_matches_schedule(salon, tmp_path):
    from openpyxl import load_workbook
    salon.book(1, "Алина", ANNA, CUT, at(12))
    salon.book(2, "Борис", MARIA, MANI, at(11))
    path = tmp_path / "x.xlsx"
    assert salon.export_xlsx(path, DAY, DAY) == 2
    rows = list(load_workbook(path).active.values)
    assert rows[0] == tuple(Salon.EXPORT_HEADER)
    assert rows[1][4:7] == ("Мария", "Маникюр", "Борис")        # по времени: 11:00 раньше 12:00
    assert rows[-1][-1] == 1800 + 2200


def test_dialog_full_flow_and_taken_message(salon, clock, tmp_path):
    d = Dialog(salon, [900], tmp_path)
    r = d.handle(1, "Алина", "slot:1:1:202612021200")
    assert "Подтвердить" in [t for row in r.buttons for t, _ in row]
    ok = d.handle(1, "Алина", "ok:1:1:202612021200")
    assert "запись №1 подтверждена" in ok.text
    taken = d.handle(2, "Борис", "ok:1:1:202612021200")
    assert "только что заняли" in taken.text
    assert "Ср 2 дек, 12:00" in d.handle(1, "Алина", "my").text
    assert "отменена" in d.handle(1, "Алина", "cxok:1").text
    assert "нет предстоящих" in d.handle(1, "Алина", "my").text


def test_dialog_admin_rights_and_close_notifies(salon, tmp_path):
    d = Dialog(salon, [900], tmp_path)
    salon.book(1, "Алина", ANNA, CUT, at(12))
    assert "только администратору" in d.handle(1, "Алина", "adm:2026-12-02").text
    assert "Алина" in d.handle(900, "Админ", "adm:2026-12-02").text
    res = d.handle(900, "Админ", "close:2026-12-02")
    assert res.notify and res.notify[0][0] == 1
    x = d.handle(900, "Админ", "xlsx:2026-12-02")
    assert x.file.endswith(".xlsx")


def test_dialog_blocks_someone_elses_booking(salon, tmp_path):
    d = Dialog(salon, [], tmp_path)
    b = salon.book(1, "Алина", ANNA, CUT, at(12))
    assert "не найдена" in d.handle(2, "Борис", f"cx:{b.id}").text


def test_bot_module_imports():
    import bot
    assert callable(bot.main)
