"""Optional school-calendar configuration without personal or local data.

Webtop does not provide a dependable vacation feed. Populate VACATIONS and
SHORT_DAYS from your own school's published calendar. The public repository
ships empty so it does not disclose a school, city, or after-school program.
"""
from dataclasses import dataclass
from datetime import date, timedelta

from schedule_times import israeli_day_index


@dataclass(frozen=True)
class Camp:
    start: date
    end: date
    days: int

    def covers(self, day: date) -> bool:
        return self.start <= day <= self.end

    def runs_on(self, day: date) -> bool:
        return self.covers(day) and day.weekday() not in (4, 5)


@dataclass(frozen=True)
class Vacation:
    name: str
    emoji: str
    start: date
    end: date
    resume: date
    camp: Camp | None = None

    def covers(self, day: date) -> bool:
        return self.start <= day <= self.end

    @property
    def days_off(self) -> int:
        return (self.resume - self.start).days

    @property
    def camp_days(self) -> int:
        return self.camp.days if self.camp else 0

    @property
    def free_days(self) -> int:
        return self.days_off - self.camp_days


@dataclass(frozen=True)
class ShortDay:
    name: str
    emoji: str
    day: date
    ends_at: str
    afterschool_closed: bool = False


VACATIONS: list[Vacation] = [
    # Vacation("Holiday", "🏖️", date(2026, 10, 1), date(2026, 10, 2), date(2026, 10, 4)),
]
SHORT_DAYS: list[ShortDay] = [
    # ShortDay("Short day", "🕐", date(2026, 11, 1), "12:00"),
]


def _school_year_start(today: date | None = None) -> date:
    today = today or date.today()
    year = today.year if today.month >= 9 else today.year - 1
    return date(year, 9, 1)


YEAR_FIRST_DAY = _school_year_start()
YEAR_LAST_DAY = date(YEAR_FIRST_DAY.year + 1, 8, 31)


def fmt_days_off(count: int) -> str:
    if count == 1:
        return "יום חופש אחד"
    if count == 2:
        return "יומיים חופש"
    return f"{count} ימי חופש"


def fmt_day(day: date) -> str:
    weekdays = {6: "ראשון", 0: "שני", 1: "שלישי", 2: "רביעי", 3: "חמישי", 4: "שישי", 5: "שבת"}
    return f"{weekdays[day.weekday()]} {day.strftime('%d/%m')}"


def on_date(day: date) -> Vacation | None:
    return next((vacation for vacation in VACATIONS if vacation.covers(day)), None)


def short_day_on(day: date) -> ShortDay | None:
    return next((item for item in SHORT_DAYS if item.day == day), None)


def next_after(day: date) -> Vacation | None:
    upcoming = [vacation for vacation in VACATIONS if vacation.start > day]
    return min(upcoming, key=lambda vacation: vacation.start) if upcoming else None


def week_off_days(sunday: date) -> dict[int, str]:
    """Return day-index labels for configured vacations in a Sunday–Friday week."""
    result: dict[int, str] = {}
    for offset in range(6):
        day = sunday + timedelta(days=offset)
        vacation = on_date(day)
        if vacation:
            result[israeli_day_index(day)] = vacation.name
    return result


def format_list(today: date | None = None) -> str:
    today = today or date.today()
    upcoming = [vacation for vacation in VACATIONS if vacation.end >= today]
    short_days = [item for item in SHORT_DAYS if item.day >= today]
    if not upcoming and not short_days:
        return "🌴 <b>לוח חופשות</b>\n\nלא הוגדר לוח חופשות מקומי."

    lines = ["🌴 <b>לוח חופשות</b>"]
    for vacation in upcoming:
        span = fmt_day(vacation.start) if vacation.start == vacation.end else f"{fmt_day(vacation.start)} – {fmt_day(vacation.end)}"
        lines.extend(("", f"{vacation.emoji} <b>{vacation.name}</b>", span, f"חוזרים ללימודים: {fmt_day(vacation.resume)}"))
    for item in short_days:
        lines.extend(("", f"{item.emoji} <b>{item.name}</b>", f"{fmt_day(item.day)} — עד {item.ends_at}"))
    return "\n".join(lines)


def fmt_camp(vac: Vacation) -> str:
    """The camp line for a vacation, or '' when the צהרון is closed throughout."""
    camp = vac.camp
    if not camp:
        return ""
    span = fmt_day(camp.start) if camp.start == camp.end else f"{fmt_day(camp.start)} – {fmt_day(camp.end)}"
    days = "יום קייטנה אחד" if camp.days == 1 else f"{camp.days} ימי קייטנה"
    return f"🏕️ קייטנת צהרון: {span} ({days})"
