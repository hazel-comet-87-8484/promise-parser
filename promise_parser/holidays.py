"""Rule-based JP / US-federal holiday calendars.

Claimed range: 2021-2030, under the rules in force in 2026.  One-off
executive-order closures (US) and one-off imperial-event holidays (JP)
are NOT included; the README says so.  Dates are computed from the
statutory rules, not copied tables:

JP (Act on National Holidays): 16 national holidays incl. Happy-Monday
moves, equinox days (standard 1980-2099 approximation formula, which
matches the Cabinet Office list for every year in the claimed range),
substitute holidays (Sunday holiday -> next non-holiday day) and
citizens' holidays (a day sandwiched between two national holidays).

US (5 U.S.C. 6103): 11 federal holidays; fixed-date holidays falling on
Saturday are observed the Friday before, on Sunday the Monday after.
Only the observed weekday is returned for weekend fixed dates, because
that is the day offices close -- the actual date is a weekend anyway.
"""

from __future__ import annotations

from datetime import date, timedelta
from functools import lru_cache

CALENDAR_MIN_YEAR, CALENDAR_MAX_YEAR = 2021, 2030


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """n-th (1-based) weekday of a month; n=-1 means the last one."""
    if n == -1:
        nxt = date(year + (month == 12), month % 12 + 1, 1)
        d = nxt - timedelta(days=1)
        return d - timedelta(days=(d.weekday() - weekday) % 7)
    d = date(year, month, 1)
    return d + timedelta(days=(weekday - d.weekday()) % 7 + 7 * (n - 1))


def _jp_national(year: int) -> dict[date, str]:
    vernal = int(20.8431 + 0.242194 * (year - 1980) - (year - 1980) // 4)
    autumnal = int(23.2488 + 0.242194 * (year - 1980) - (year - 1980) // 4)
    return {
        date(year, 1, 1): "New Year's Day (元日)",
        _nth_weekday(year, 1, 0, 2): "Coming of Age Day (成人の日)",
        date(year, 2, 11): "National Foundation Day (建国記念の日)",
        date(year, 2, 23): "Emperor's Birthday (天皇誕生日)",
        date(year, 3, vernal): "Vernal Equinox Day (春分の日)",
        date(year, 4, 29): "Showa Day (昭和の日)",
        date(year, 5, 3): "Constitution Memorial Day (憲法記念日)",
        date(year, 5, 4): "Greenery Day (みどりの日)",
        date(year, 5, 5): "Children's Day (こどもの日)",
        _nth_weekday(year, 7, 0, 3): "Marine Day (海の日)",
        date(year, 8, 11): "Mountain Day (山の日)",
        _nth_weekday(year, 9, 0, 3): "Respect for the Aged Day (敬老の日)",
        date(year, 9, autumnal): "Autumnal Equinox Day (秋分の日)",
        _nth_weekday(year, 10, 0, 2): "Sports Day (スポーツの日)",
        date(year, 11, 3): "Culture Day (文化の日)",
        date(year, 11, 23): "Labour Thanksgiving Day (勤労感謝の日)",
    }


@lru_cache(maxsize=None)
def jp_holidays(year: int) -> dict[date, str]:
    national = _jp_national(year)
    result = dict(national)
    # Citizens' holiday: a non-holiday sandwiched between national holidays.
    for d in list(national):
        mid = d + timedelta(days=1)
        if mid not in national and mid + timedelta(days=1) in national:
            result[mid] = "Citizens' Holiday (国民の休日)"
    # Substitute holiday: Sunday national holiday -> next non-holiday day.
    for d in sorted(national):
        if d.weekday() == 6:
            sub = d + timedelta(days=1)
            while sub in result:
                sub += timedelta(days=1)
            result[sub] = f"Substitute Holiday (振替休日) for {national[d]}"
    return result


@lru_cache(maxsize=None)
def us_holidays(year: int) -> dict[date, str]:
    result: dict[date, str] = {}

    def fixed(month: int, day: int, name: str) -> None:
        d = date(year, month, day)
        if d.weekday() == 5:      # Saturday -> observed Friday before
            d -= timedelta(days=1)
            name += " (observed)"
        elif d.weekday() == 6:    # Sunday -> observed Monday after
            d += timedelta(days=1)
            name += " (observed)"
        result[d] = name

    fixed(1, 1, "New Year's Day")
    result[_nth_weekday(year, 1, 0, 3)] = "Birthday of Martin Luther King, Jr."
    result[_nth_weekday(year, 2, 0, 3)] = "Washington's Birthday"
    result[_nth_weekday(year, 5, 0, -1)] = "Memorial Day"
    fixed(6, 19, "Juneteenth National Independence Day")
    fixed(7, 4, "Independence Day")
    result[_nth_weekday(year, 9, 0, 1)] = "Labor Day"
    result[_nth_weekday(year, 10, 0, 2)] = "Columbus Day"
    fixed(11, 11, "Veterans Day")
    result[_nth_weekday(year, 11, 3, 4)] = "Thanksgiving Day"
    fixed(12, 25, "Christmas Day")
    return result


_CALENDARS = {"JP": jp_holidays, "US": us_holidays}


def holiday_name(calendar: str, d: date) -> str | None:
    """Name of the holiday on ``d`` under ``calendar``, else None.

    Adjacent years are checked too: an observed US holiday can fall in
    the neighbouring calendar year (e.g. Jan 1 on Saturday is observed
    on Dec 31 of the previous year).
    """
    fn = _CALENDARS[calendar]
    for year in (d.year - 1, d.year, d.year + 1):
        name = fn(year).get(d)
        if name:
            return name
    return None
