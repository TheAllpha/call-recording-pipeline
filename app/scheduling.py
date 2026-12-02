"""Arayanın isteğini gerçek bir saate çevirir ve CRM slotlarından birini seçer.
Ağ yok, veritabanı yok: sadece hesap."""
from datetime import date, datetime, time, timedelta, timezone

TR = timezone(timedelta(hours=3))  # Türkiye sabit UTC+3
WEEKDAYS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
            "friday": 4, "saturday": 5, "sunday": 6}
RELATIVE = {"today": 0, "tomorrow": 1, "day_after_tomorrow": 2}
# Slot başlangıç saatleri için aralıklar: [başla, bitir)
PART_OF_DAY = {"morning": (10, 12), "afternoon": (12, 17), "evening": (17, 18)}


def requested_day(meeting, recorded_at):
    """Arayan hangi günü istedi? Bilinmiyorsa None."""
    today = recorded_at.astimezone(TR).date()
    if meeting.get("relative_day") in RELATIVE:
        return today + timedelta(days=RELATIVE[meeting["relative_day"]])
    if meeting.get("day_of_month"):
        try:
            return date(today.year, meeting.get("month") or today.month,
                        int(meeting["day_of_month"]))
        except ValueError:
            return None
    weekday = WEEKDAYS.get(meeting.get("weekday"))
    if meeting.get("next_week"):
        monday = today + timedelta(days=7 - today.weekday())
        return monday + timedelta(days=weekday or 0)
    if weekday is not None:
                return today + timedelta(days=(weekday - today.weekday()) % 7)
    return None


def _first(free, condition):
    return next((s for s in free if condition(s)), None)


def choose_slot(meeting, recorded_at, slots, taken=()):
    """Döner: (istenen_saat veya None, seçilen_slot veya None).
    slots: CRM'den gelen liste. taken: bizim zaten ayırdığımız başlangıçlar."""
    taken = {datetime.fromisoformat(t) for t in taken}
    free = sorted(
        s for s in (datetime.fromisoformat(x["start"]) for x in slots if x["available"])
        if s >= recorded_at and s not in taken
    )
    day = requested_day(meeting, recorded_at)
    window = PART_OF_DAY.get(meeting.get("part_of_day"))
    hhmm = meeting.get("time")

    if day and hhmm:
        h, m = (int(x) for x in hhmm.split(":"))
        requested = datetime.combine(day, time(h, m), tzinfo=TR)
        return requested, _first(free, lambda s: s >= requested)
    if day and window:
        requested = datetime.combine(day, time(window[0]), tzinfo=TR)
        inside = [s for s in free if s.date() == day and window[0] <= s.hour < window[1]]
        return requested, (inside[0] if inside else _first(free, lambda s: s >= requested))
    if day:
        requested = datetime.combine(day, time(10), tzinfo=TR)
        return requested, _first(free, lambda s: s >= requested)
    if window:
        inside = [s for s in free if window[0] <= s.hour < window[1]]
        return None, (inside[0] if inside else _first(free, lambda s: True))
    return None, _first(free, lambda s: True)