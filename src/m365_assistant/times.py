"""Time zones and how times are shown: always in the user's time zone, a date always with its weekday
("Thu 10 Dec, 15:00"), and the 24-hour clock unless the user's mailbox settings say otherwise (06 §2, 06 §9)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# Windows time zone names, as Outlook mailbox settings give them, to IANA names (from CLDR's windowsZones).
WINDOWS_ZONES = {
    "Arabian Standard Time": "Asia/Dubai",
    "Arab Standard Time": "Asia/Riyadh",
    "Arabic Standard Time": "Asia/Baghdad",
    "Egypt Standard Time": "Africa/Cairo",
    "Jordan Standard Time": "Asia/Amman",
    "Middle East Standard Time": "Asia/Beirut",
    "Iran Standard Time": "Asia/Tehran",
    "Turkey Standard Time": "Europe/Istanbul",
    "Pakistan Standard Time": "Asia/Karachi",
    "India Standard Time": "Asia/Kolkata",
    "Sri Lanka Standard Time": "Asia/Colombo",
    "Bangladesh Standard Time": "Asia/Dhaka",
    "Nepal Standard Time": "Asia/Kathmandu",
    "Singapore Standard Time": "Asia/Singapore",
    "China Standard Time": "Asia/Shanghai",
    "Tokyo Standard Time": "Asia/Tokyo",
    "AUS Eastern Standard Time": "Australia/Sydney",
    "E. Africa Standard Time": "Africa/Nairobi",
    "South Africa Standard Time": "Africa/Johannesburg",
    "W. Central Africa Standard Time": "Africa/Lagos",
    "Morocco Standard Time": "Africa/Casablanca",
    "Russian Standard Time": "Europe/Moscow",
    "GMT Standard Time": "Europe/London",
    "Greenwich Standard Time": "Atlantic/Reykjavik",
    "W. Europe Standard Time": "Europe/Berlin",
    "Romance Standard Time": "Europe/Paris",
    "Central Europe Standard Time": "Europe/Budapest",
    "Central European Standard Time": "Europe/Warsaw",
    "GTB Standard Time": "Europe/Bucharest",
    "FLE Standard Time": "Europe/Kiev",
    "Eastern Standard Time": "America/New_York",
    "Central Standard Time": "America/Chicago",
    "Mountain Standard Time": "America/Denver",
    "Pacific Standard Time": "America/Los_Angeles",
    "UTC": "UTC",
    "Coordinated Universal Time": "UTC",
    "tzone://Microsoft/Utc": "UTC",
}


def zone_for(name: str | None) -> ZoneInfo | None:
    """A Windows or IANA time zone name as a ZoneInfo, or None if it isn't known."""
    if not name:
        return None
    try:
        return ZoneInfo(WINDOWS_ZONES.get(name.strip(), name.strip()))
    except (ZoneInfoNotFoundError, ValueError):
        return None


def uses_24_hour_clock(time_format: str | None) -> bool:
    """Outlook's time format: "HH:mm" is 24-hour, "h:mm tt" is 12-hour. Unknown means 24-hour."""
    return not time_format or "H" in time_format or "tt" not in time_format


# Day and month names from tables, not strftime, so the process locale can't change them. Arabic as used in the
# UAE: Gregorian month names and Western digits (06 §9).
DAY_NAMES = {
    "en": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
    "ar": ("الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"),
}
MONTH_NAMES = {
    "en": ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
    "ar": (
        "يناير",
        "فبراير",
        "مارس",
        "أبريل",
        "مايو",
        "يونيو",
        "يوليو",
        "أغسطس",
        "سبتمبر",
        "أكتوبر",
        "نوفمبر",
        "ديسمبر",
    ),
}
_WORDS = {
    "en": {"am": "am", "pm": "pm", "all_day": "all day", "comma": ","},
    "ar": {"am": "ص", "pm": "م", "all_day": "طوال اليوم", "comma": "،"},
}


@dataclass(frozen=True, slots=True)
class TimeStyle:
    """How one user sees times. The tools give the model English times; replies use the reply's language."""

    zone: tzinfo
    hour24: bool
    now: datetime  # aware, for deciding when to show the year
    language: str = "en"  # "en" or "ar"

    def local(self, moment: datetime) -> datetime:
        if moment.tzinfo is None:
            raise ValueError("Times must be timezone-aware.")
        return moment.astimezone(self.zone)

    def in_language(self, language: str) -> TimeStyle:
        return replace(self, language=language if language in DAY_NAMES else "en")

    def today(self) -> date:
        return self.local(self.now).date()

    def day(self, value: datetime | date) -> str:
        """ "Thu 10 Dec" ("الخميس 10 ديسمبر"), with the year when it isn't this year."""
        when = self.local(value).date() if isinstance(value, datetime) else value
        names, months = DAY_NAMES[self.language], MONTH_NAMES[self.language]
        text = f"{names[when.weekday()]} {when.day} {months[when.month - 1]}"
        return text if when.year == self.today().year else f"{text} {when.year}"

    def clock(self, moment: datetime) -> str:
        local = self.local(moment)
        if self.hour24:
            return f"{local:%H:%M}"
        hour = local.hour % 12 or 12
        return f"{hour}:{local:%M} {_WORDS[self.language]['am' if local.hour < 12 else 'pm']}"

    def when(self, moment: datetime) -> str:
        """ "Thu 10 Dec, 15:00" """
        return f"{self.day(moment)}{_WORDS[self.language]['comma']} {self.clock(moment)}"

    def span(self, start: datetime, end: datetime, *, all_day: bool = False, zone: tzinfo | None = None) -> str:
        """ "Thu 10 Dec, 15:00–15:30", "Thu 10 Dec, all day" or "Thu 10 Dec – Sat 12 Dec, all day".

        An all-day event runs from midnight to midnight in the zone it was created in (`zone`, if known), so its
        days are read there: in the user's zone it could look like two days."""
        words = _WORDS[self.language]
        if all_day:
            days_zone = zone or self.zone
            first = start.astimezone(days_zone).date()
            last = max(first, (end.astimezone(days_zone) - timedelta(minutes=1)).date())
            days = self.day(first) if first == last else f"{self.day(first)} – {self.day(last)}"
            return f"{days}{words['comma']} {words['all_day']}"
        if self.local(start).date() == self.local(end).date():
            return f"{self.when(start)}–{self.clock(end)}"
        return f"{self.when(start)} – {self.when(end)}"

    def day_start(self, day: date) -> datetime:
        """Midnight at the start of `day` in the user's zone."""
        return datetime(day.year, day.month, day.day, tzinfo=self.zone)
