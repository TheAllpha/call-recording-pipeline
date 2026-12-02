from datetime import datetime

from app.scheduling import TR, choose_slot

NOW = datetime(2026, 10, 30, 11, 39, tzinfo=TR)  # Cuma, çağrı saati


def at(month, day, hour):
    return datetime(2026, month, day, hour, tzinfo=TR)


def make_slots():
    full = {at(10, 30, 13), at(11, 2, 12), at(11, 2, 13)}  # dolu olanlar
    slots = []
    for month, day in [(10, 30), (11, 2), (11, 3)]:
        for hour in range(10, 18):
            start = at(month, day, hour)
            slots.append({"start": start.isoformat(), "available": start not in full})
    return slots


def meeting(**kw):
    base = {"relative_day": None, "weekday": None, "next_week": False,
            "day_of_month": None, "month": None, "time": None, "part_of_day": None}
    base.update(kw)
    return base


def test_saturday_request_moves_to_monday():
    _, booked = choose_slot(meeting(relative_day="tomorrow", time="16:00"), NOW, make_slots())
    assert booked == at(11, 2, 10)


def test_full_slot_moves_to_next_free():
    _, booked = choose_slot(meeting(weekday="monday", time="12:00"), NOW, make_slots())
    assert booked == at(11, 2, 14)


def test_today_full_slot_gets_next_hour():
    _, booked = choose_slot(meeting(relative_day="today", time="13:00"), NOW, make_slots())
    assert booked == at(10, 30, 14)


def test_after_hours_request_moves_to_next_day():
    _, booked = choose_slot(meeting(relative_day="today", time="18:00"), NOW, make_slots())
    assert booked == at(11, 2, 10)


def test_no_time_gets_earliest_free_after_call():
    requested, booked = choose_slot(meeting(), NOW, make_slots())
    assert requested is None
    assert booked == at(10, 30, 12)


def test_already_taken_slot_is_skipped():
    taken = [at(11, 2, 10).isoformat()]
    _, booked = choose_slot(meeting(relative_day="tomorrow", time="18:00"), NOW, make_slots(), taken)
    assert booked == at(11, 2, 11)


def test_nothing_free_means_followup():
    _, booked = choose_slot(meeting(relative_day="today", time="10:00"), NOW, [])
    assert booked is None

def test_same_weekday_as_call_means_today():  # (LLM bazen sadece "cuma" yazıyor)
    _, booked = choose_slot(meeting(weekday="friday", time="18:00"), NOW, make_slots())
    assert booked == at(11, 2, 10)