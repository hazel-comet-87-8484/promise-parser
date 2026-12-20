"""Core parser: deadline phrase -> resolved / ambiguous / invalid / unsupported.

Layering (each layer only depends on the ones above it):

1. Normalisation  -- Unicode, length and control-character guards.
2. Extraction     -- deadline modifier, timezone, time of day, date phrase.
                     Unknown leftover words are kept, never silently dropped.
3. Resolution     -- calendar arithmetic, DST gap/fold detection, and the
                     ambiguity policy.  This layer never guesses: anything
                     that is not unique becomes ``ambiguous`` with named
                     reason codes and candidates.

The core is a pure function of (text, reference, tz, policies).  It never
reads the system clock, so every result is reproducible in tests.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from .holidays import CALENDAR_MAX_YEAR, CALENDAR_MIN_YEAR, holiday_name

MAX_INPUT_CHARS = 10_000
MIN_YEAR, MAX_YEAR = 1970, 2100
MAX_RELATIVE = 100_000

STATUSES = ("resolved", "ambiguous", "invalid", "unsupported")

# Reason codes (stable, machine-readable; documented in README).
EMPTY_INPUT = "EMPTY_INPUT"
INPUT_TOO_LONG = "INPUT_TOO_LONG"
CONTROL_CHARACTERS = "CONTROL_CHARACTERS"
NO_DATE_OR_TIME = "NO_DATE_OR_TIME"
UNKNOWN_TOKEN = "UNKNOWN_TOKEN"
INVALID_DATE = "INVALID_DATE"
INVALID_TIME = "INVALID_TIME"
LEAP_SECOND_UNSUPPORTED = "LEAP_SECOND_UNSUPPORTED"
WEEKDAY_MISMATCH = "WEEKDAY_MISMATCH"
CONFLICTING_TIMEZONE = "CONFLICTING_TIMEZONE"
OFFSET_OUT_OF_RANGE = "OFFSET_OUT_OF_RANGE"
OUT_OF_RANGE = "OUT_OF_RANGE"
YEAR_OUT_OF_RANGE = "YEAR_OUT_OF_RANGE"
TWO_DIGIT_YEAR = "TWO_DIGIT_YEAR"
DATE_ONLY = "DATE_ONLY"
DATE_OMITTED = "DATE_OMITTED"
YEAR_OMITTED = "YEAR_OMITTED"
AMPM_MISSING = "AMPM_MISSING"
NEXT_WEEKDAY_AMBIGUOUS = "NEXT_WEEKDAY_AMBIGUOUS"
WEEKDAY_AMBIGUOUS = "WEEKDAY_AMBIGUOUS"
THIS_WEEKDAY_PAST = "THIS_WEEKDAY_PAST"
DATE_ORDER_AMBIGUOUS = "DATE_ORDER_AMBIGUOUS"
TZ_ABBREV_AMBIGUOUS = "TZ_ABBREV_AMBIGUOUS"
EOD_UNDEFINED = "EOD_UNDEFINED"
DST_GAP = "DST_GAP"
DST_FOLD = "DST_FOLD"
VAGUE_EXPRESSION = "VAGUE_EXPRESSION"
RECURRING_UNSUPPORTED = "RECURRING_UNSUPPORTED"
MONTH_END_CLAMP = "MONTH_END_CLAMP"
INTERVAL_EXPRESSION = "INTERVAL_EXPRESSION"


@dataclass
class Candidate:
    label: str
    utc: str | None = None          # ISO 8601 instant, when the candidate is one
    interval: list[str] | None = None  # [start, end) ISO instants, when it is a span

    def to_dict(self) -> dict:
        return {"label": self.label, "utc": self.utc, "interval": self.interval}


@dataclass
class Result:
    status: str
    text: str
    reference: str
    tz: str
    utc: str | None = None
    interval: list[str] | None = None
    candidates: list[Candidate] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    trace: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "input": self.text,
            "reference": self.reference,
            "tz": self.tz,
            "utc": self.utc,
            "interval": self.interval,
            "candidates": [c.to_dict() for c in self.candidates],
            "reasons": self.reasons,
            "assumptions": self.assumptions,
            "warnings": self.warnings,
            "trace": self.trace,
        }


MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
WEEKDAYS = {
    "monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1,
    "wednesday": 2, "wed": 2, "thursday": 3, "thu": 3, "thur": 3, "thurs": 3,
    "friday": 4, "fri": 4, "saturday": 5, "sat": 5, "sunday": 6, "sun": 6,
}
# Abbreviations with exactly one common meaning -> fixed offset (hours).
TZ_ABBREV_UNIQUE = {
    "utc": 0.0, "gmt": 0.0, "jst": 9.0, "kst": 9.0, "est": -5.0, "edt": -4.0,
    "pst": -8.0, "pdt": -7.0, "mst": -7.0, "mdt": -6.0, "cet": 1.0,
    "cest": 2.0, "eet": 2.0, "aest": 10.0, "nzst": 12.0, "hkt": 8.0, "sgt": 8.0,
}
# Abbreviations with several common meanings -> never resolved silently.
TZ_ABBREV_MULTI = {
    "cst": [("US Central Standard Time", -6.0), ("China Standard Time", 8.0),
            ("Cuba Standard Time", -5.0)],
    "ist": [("India Standard Time", 5.5), ("Irish Standard Time", 1.0),
            ("Israel Standard Time", 2.0)],
    "bst": [("British Summer Time", 1.0), ("Bangladesh Standard Time", 6.0)],
    "ast": [("Atlantic Standard Time", -4.0), ("Arabia Standard Time", 3.0)],
}
FILLER = {"at", "on", "the", "of", "a", "an", ",", ".", "の"}
# Lower-cased IANA name -> canonical name (input is lower-cased first).
_IANA = {name.lower(): name for name in available_timezones()}


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _offset_tz(hours: float) -> timezone:
    return timezone(timedelta(hours=hours))


class _Fail(Exception):
    def __init__(self, status: str, reason: str, message: str):
        self.status, self.reason, self.message = status, reason, message


def parse(text, reference: datetime, tz: str = "Asia/Tokyo",
          policies: dict | None = None, calendar: str | None = None,
          holidays=None) -> Result:
    """Parse one deadline phrase.  Never raises for bad *input text*.

    ``reference`` must be timezone-aware (it is the caller's "now" or the
    meeting time).  ``policies`` may resolve specific ambiguities; every
    policy actually applied is recorded in ``result.assumptions``.
    ``calendar`` is "JP", "US" or None (weekends only) for business-day
    arithmetic; ``holidays`` is an optional iterable of extra ISO dates
    (or ``date`` objects) treated as non-business days.
    """
    policies = dict(policies or {})
    if not isinstance(text, str):
        text = "" if text is None else str(text)
    ref_iso = _iso(reference) if isinstance(reference, datetime) and reference.tzinfo else ""
    result = Result(status="invalid", text=text, reference=ref_iso, tz=tz)
    try:
        if not isinstance(reference, datetime) or reference.tzinfo is None:
            raise _Fail("invalid", NO_DATE_OR_TIME,
                        "reference must be a timezone-aware datetime")
        try:
            speaker_zone = ZoneInfo(tz)
        except (ZoneInfoNotFoundError, ValueError, KeyError):
            raise _Fail("unsupported", UNKNOWN_TOKEN, f"unknown timezone: {tz!r}")
        cal = str(calendar).upper() if calendar else None
        if cal in (None, "NONE"):
            cal = None
        elif cal not in ("JP", "US"):
            raise _Fail("unsupported", UNKNOWN_TOKEN,
                        f"unknown holiday calendar: {calendar!r} (use JP, US or none)")
        extra = set()
        for h in holidays or ():
            try:
                extra.add(h if isinstance(h, date) else date.fromisoformat(str(h)))
            except ValueError:
                raise _Fail("invalid", INVALID_DATE, f"bad holiday date: {h!r}")
        result._calendar, result._extra_holidays = cal, extra
        _parse_into(result, text, reference, speaker_zone, policies)
    except _Fail as fail:
        result.status = fail.status
        if fail.reason not in result.reasons:
            result.reasons.append(fail.reason)
        result.trace.append(fail.message)
    except Exception as exc:  # last-resort guard: hostile input must not crash us
        result.status = "invalid"
        result.reasons.append(NO_DATE_OR_TIME)
        result.trace.append(f"unparseable input ({type(exc).__name__})")
    return result


def _parse_into(r: Result, text: str, reference: datetime,
                speaker_zone: ZoneInfo, policies: dict) -> None:
    # ---- 1. normalisation -------------------------------------------------
    if len(text) > MAX_INPUT_CHARS:
        raise _Fail("invalid", INPUT_TOO_LONG,
                    f"input is {len(text)} chars; limit is {MAX_INPUT_CHARS}")
    if any(unicodedata.category(ch) == "Cc" and ch not in "\t\n" for ch in text):
        raise _Fail("invalid", CONTROL_CHARACTERS, "input contains control characters")
    norm = unicodedata.normalize("NFKC", text).strip().lower()
    norm = re.sub(r"\s+", " ", norm)
    if not norm or not re.search(r"[^\W_]", norm, re.UNICODE):
        raise _Fail("invalid", EMPTY_INPUT, "input is empty or punctuation only")
    r.trace.append(f"normalised: {norm!r}")
    ref_local = reference.astimezone(speaker_zone)

    # ---- recurring / vague: recognised, but never turned into an instant --
    if re.search(r"\bevery\b|\bweekly\b|\bdaily\b|\bmonthly\b", norm):
        raise _Fail("unsupported", RECURRING_UNSUPPORTED,
                    "recurring expressions are out of scope")
    if re.search(r"\b(asap|soon|sometime|eventually|later)\b", norm):
        r.status = "ambiguous"
        r.reasons.append(VAGUE_EXPRESSION)
        r.trace.append("vague expression: no instant can be derived")
        return

    work = " " + norm + " "
    m = re.search(r"\s*(までに|まで)\s*$", work)
    if m:
        r.trace.append("deadline modifier: まで")
        work = work[:m.start()] + " "

    # ---- deadline modifier -------------------------------------------------
    m = re.match(r"\s*(by|before|due|no later than|until)\s+", work)
    if m:
        r.trace.append(f"deadline modifier: {m.group(1)!r}")
        if m.group(1) == "before":
            r.warnings.append("exclusive bound: the instant itself is too late")
        work = " " + work[m.end():]

    # ---- timezone ----------------------------------------------------------
    zone = speaker_zone
    zone_label = r.tz
    explicit_zone = False
    explicit_offset = None
    m = re.search(r"\b([a-z]+/[a-z_]+(?:/[a-z_]+)?)\b", work)
    if m:
        try:
            canonical = _IANA.get(m.group(1))
            if canonical is None:
                raise ZoneInfoNotFoundError(m.group(1))
            zone = ZoneInfo(canonical)
            zone_label = canonical
            explicit_zone = True
            r.trace.append(f"iana timezone: {m.group(1)}")
            work = work[:m.start()] + " " + work[m.end():]
        except (ZoneInfoNotFoundError, ValueError, KeyError):
            raise _Fail("unsupported", UNKNOWN_TOKEN,
                        f"unknown IANA timezone: {m.group(1)}")
    m = re.search(r"(?<![\d:])([+-])(\d{1,2}):(\d{2})\b", work)
    if m:
        sign = 1 if m.group(1) == "+" else -1
        hours = sign * (int(m.group(2)) + int(m.group(3)) / 60)
        if int(m.group(3)) >= 60 or hours > 14 or hours < -12:
            raise _Fail("invalid", OFFSET_OUT_OF_RANGE,
                        f"UTC offset {m.group(0)} is outside -12:00..+14:00")
        explicit_offset = hours
        r.trace.append(f"explicit UTC offset: {m.group(0)}")
        work = work[:m.start()] + " " + work[m.end():]
    abbrev = None
    for token in list(TZ_ABBREV_UNIQUE) + list(TZ_ABBREV_MULTI):
        m = re.search(rf"\b{token}\b", work)
        if m:
            abbrev = token
            work = work[:m.start()] + " " + work[m.end():]
            break
    if abbrev and abbrev in TZ_ABBREV_MULTI and "tz_abbrev" not in policies:
        # Candidates need a date/time first; remember and finish parsing so
        # the candidates can carry real instants.
        r.trace.append(f"ambiguous timezone abbreviation: {abbrev.upper()}")
    elif abbrev:
        hours = (float(policies["tz_abbrev"]) if abbrev in TZ_ABBREV_MULTI
                 else TZ_ABBREV_UNIQUE[abbrev])
        if abbrev in TZ_ABBREV_MULTI:
            r.assumptions.append(f"policy tz_abbrev={policies['tz_abbrev']} applied to {abbrev.upper()}")
        else:
            r.assumptions.append(
                f"{abbrev.upper()} read as fixed UTC{hours:+g} (abbreviations carry no DST rules)")
        if explicit_offset is not None and explicit_offset != hours:
            raise _Fail("invalid", CONFLICTING_TIMEZONE,
                        f"{abbrev.upper()} conflicts with explicit offset")
        zone, zone_label = _offset_tz(hours), abbrev.upper()
        explicit_offset = None
    if explicit_offset is not None:
        if explicit_zone:
            # IANA zone plus offset: checked against the resolved date below.
            r.trace.append("IANA zone and explicit offset both present; will cross-check")
        else:
            zone, zone_label = _offset_tz(explicit_offset), f"UTC{explicit_offset:+g}"
            explicit_offset = None

    # ---- end-of-day ---------------------------------------------------------
    eod = False
    m = re.search(r"\b(eod|end of day|close of business|cob)\b", work)
    if m:
        eod = True
        r.trace.append("end-of-day marker")
        work = work[:m.start()] + " " + work[m.end():]
    m = re.search(r"\b(eow|end of week)\b", work)
    if m:
        eod = True
        work = work[:m.start()] + " friday " + work[m.end():]
        r.trace.append("end-of-week read as Friday end-of-day (assumption recorded)")
        r.assumptions.append("end of week = Friday (work week)")

    # ---- time of day ---------------------------------------------------------
    tod, tod_ambiguous = None, None  # time | (am_time, pm_time)
    if re.search(r"正午", work):
        tod = time(12, 0)
        work = re.sub(r"正午", " ", work)
        r.trace.append("time: 正午 (noon)")
    m = re.search(r"(午前|午後)?\s*(\d{1,2})時(?!間)(?:\s*(\d{1,2})分)?(?:\s*(\d{1,2})秒)?", work) \
        if tod is None else None
    if m:
        marker, hour = m.group(1), int(m.group(2))
        minute, second = int(m.group(3) or 0), int(m.group(4) or 0)
        _check_minute_second(minute, second)
        work = work[:m.start()] + " " + work[m.end():]
        if hour == 24 and minute == 0 and second == 0 and not marker:
            r.warnings.append("24時 read as 00:00 of the following day")
            r.assumptions.append("24時 = next-day 00:00")
            _finish(r, work, ref_local, zone, zone_label, time(0, 0), None,
                    eod, abbrev, explicit_offset, policies, day_shift=1)
            return
        if marker:
            if not 0 <= hour <= 12 or (marker == "午後" and hour == 0):
                raise _Fail("invalid", INVALID_TIME,
                            f"{marker}{hour}時 is not a 12-hour time")
            hour24 = hour % 12 + (12 if marker == "午後" else 0)
            tod = time(hour24, minute, second)
            r.trace.append(f"time: {marker}{hour}時 = {tod.isoformat()}")
        elif hour > 24:
            raise _Fail("invalid", INVALID_TIME,
                        f"{hour}時 is refused (late-night notation is out of scope)")
        elif 1 <= hour <= 12:
            if policies.get("ampm") in ("am", "pm"):
                tod = time(hour % 12 + (12 if policies["ampm"] == "pm" else 0),
                           minute, second)
                r.assumptions.append(f"policy ampm={policies['ampm']} applied to {hour}時")
            else:
                tod_ambiguous = (time(hour % 12, minute, second),
                                 time(hour % 12 + 12, minute, second))
            r.trace.append(f"time {hour}時 has no 午前/午後 marker")
        else:
            tod = time(hour, minute, second)
            r.trace.append(f"time: {tod.isoformat()} (24-hour)")
    m = re.search(r"\b(noon|midday)\b", work) if tod is None else None
    if m:
        tod = time(12, 0)
        work = work[:m.start()] + " " + work[m.end():]
        r.trace.append("time: noon")
    m = re.search(r"\bmidnight\b", work)
    if m:
        tod = time(0, 0)
        r.warnings.append("midnight read as 00:00 at the start of the named date")
        work = work[:m.start()] + " " + work[m.end():]
    if tod is None:
        m = re.search(r"\b(\d{1,2})(?::(\d{2})(?::(\d{2}))?)?\s*(am|pm)\b", work)
        if m:
            hour, minute, second = int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0)
            if not 1 <= hour <= 12:
                raise _Fail("invalid", INVALID_TIME, f"{hour}{m.group(4)} is not a 12-hour time")
            _check_minute_second(minute, second)
            hour = hour % 12 + (12 if m.group(4) == "pm" else 0)
            tod = time(hour, minute, second)
            work = work[:m.start()] + " " + work[m.end():]
            r.trace.append(f"time: {tod.isoformat()}")
    if tod is None and not eod:
        m = re.search(r"\b(\d{1,2}):(\d{2})(?::(\d{2}))?\b", work)
        if m:
            hour, minute, second = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
            if hour == 24 and minute == 0 and second == 0:
                r.warnings.append("24:00 read as 00:00 of the following day")
                tod = time(0, 0)
                r.assumptions.append("24:00 = next-day 00:00")
                # date shift applied via flag below
                r.trace.append("time: 24:00 (next-day midnight)")
                work = work[:m.start()] + " " + work[m.end():]
                _finish(r, work, ref_local, zone, zone_label, tod, None,
                        eod, abbrev, explicit_offset, policies, day_shift=1)
                return
            if hour > 24:
                raise _Fail("invalid", INVALID_TIME, f"hour {hour} does not exist")
            _check_minute_second(minute, second)
            if 1 <= hour <= 12:
                am = time(hour % 12, minute, second)
                pm = time(hour % 12 + 12, minute, second)
                if policies.get("ampm") in ("am", "pm"):
                    tod = am if policies["ampm"] == "am" else pm
                    r.assumptions.append(f"policy ampm={policies['ampm']} applied to {hour}:{minute:02d}")
                else:
                    tod_ambiguous = (am, pm)
                r.trace.append(f"time {hour}:{minute:02d} has no am/pm marker")
            else:
                tod = time(hour, minute, second)
                r.trace.append(f"time: {tod.isoformat()} (24-hour)")
            work = work[:m.start()] + " " + work[m.end():]

    _finish(r, work, ref_local, zone, zone_label, tod, tod_ambiguous,
            eod, abbrev, explicit_offset, policies)


def _check_minute_second(minute: int, second: int) -> None:
    if minute >= 60:
        raise _Fail("invalid", INVALID_TIME, f"minute {minute} does not exist")
    if second == 60:
        raise _Fail("invalid", LEAP_SECOND_UNSUPPORTED,
                    "leap seconds (xx:xx:60) are explicitly not supported")
    if second > 60:
        raise _Fail("invalid", INVALID_TIME, f"second {second} does not exist")


def _finish(r, work, ref_local, zone, zone_label, tod, tod_ambiguous,
            eod, abbrev, explicit_offset, policies, day_shift=0):
    dates, date_reasons, preserve_time = _parse_date(
        r, work, ref_local, policies)
    # dates: list of (label, date) -- >1 means the date itself is ambiguous.
    if day_shift:
        dates = [(label, d + timedelta(days=day_shift)) for label, d in dates]

    if explicit_offset is not None and dates:
        probe = datetime.combine(dates[0][1], time(12, 0), tzinfo=zone)
        actual = probe.utcoffset().total_seconds() / 3600
        if actual != explicit_offset:
            raise _Fail("invalid", CONFLICTING_TIMEZONE,
                        f"{zone_label} is UTC{actual:+g} on {dates[0][1]}, "
                        f"not UTC{explicit_offset:+g}")
        r.assumptions.append("explicit offset agrees with the named zone")

    # Elapsed-time relative expressions resolve directly to an instant.
    if getattr(r, "_elapsed", None) is not None:
        instant = r._elapsed
        del r._elapsed
        if tod is not None or tod_ambiguous is not None:
            raise _Fail("invalid", INVALID_TIME,
                        "elapsed duration combined with a time of day is contradictory")
        r.status, r.utc = "resolved", _iso(instant)
        return

    if getattr(r, "_interval", None) is not None:
        label, start_d, end_d = r._interval
        del r._interval
        if tod is not None or tod_ambiguous is not None or eod:
            raise _Fail("invalid", INVALID_TIME,
                        "an interval expression combined with a time of day "
                        "is contradictory")
        start = datetime.combine(start_d, time(0, 0), tzinfo=zone)
        end = datetime.combine(end_d, time(0, 0), tzinfo=zone)
        r.interval = [_iso(start), _iso(end)]
        r.candidates.append(Candidate(f"{label} ({zone_label})",
                                      interval=r.interval))
        r.reasons.append(INTERVAL_EXPRESSION)
        r.status = "ambiguous"
        r.trace.append("interval expression: a span, not an instant")
        return

    if eod and tod is None and tod_ambiguous is None:
        if policies.get("eod"):
            tod = _parse_policy_time(policies["eod"])
            r.assumptions.append(f"policy eod={policies['eod']} applied")
        else:
            r.reasons.extend(date_reasons + [EOD_UNDEFINED])
            for label, d in dates:
                for cand_label, t in (("17:00 close of business", time(17, 0)),
                                      ("23:59:59 end of calendar day", time(23, 59, 59))):
                    r.candidates.append(Candidate(
                        f"{label} {cand_label} {zone_label}",
                        _iso(datetime.combine(d, t, tzinfo=zone))))
            r.status = "ambiguous"
            r.trace.append("EOD is undefined without a policy; candidates listed")
            return

    if tod is None and tod_ambiguous is None and not preserve_time:
        # Date-only: an interval, never a disguised midnight.
        if policies.get("date_only") in ("start", "end", "business_close") and len(dates) == 1:
            t = {"start": time(0, 0), "end": time(23, 59, 59),
                 "business_close": time(17, 0)}[policies["date_only"]]
            r.assumptions.append(f"policy date_only={policies['date_only']} applied")
            tod = t
        else:
            r.reasons.extend(date_reasons + [DATE_ONLY])
            for label, d in dates:
                start = datetime.combine(d, time(0, 0), tzinfo=zone)
                end = datetime.combine(d + timedelta(days=1), time(0, 0), tzinfo=zone)
                r.candidates.append(Candidate(f"{label} (whole day, {zone_label})",
                                              interval=[_iso(start), _iso(end)]))
            if len(dates) == 1:
                r.interval = r.candidates[0].interval
            r.status = "ambiguous"
            r.trace.append("date-only phrase is an interval, not an instant")
            return

    if preserve_time and tod is None and tod_ambiguous is None:
        tod = ref_local.timetz().replace(tzinfo=None)
        r.assumptions.append("relative date keeps the reference wall-clock time")

    times = [("am", tod_ambiguous[0]), ("pm", tod_ambiguous[1])] \
        if tod_ambiguous else [("", tod)]
    if tod_ambiguous:
        r.reasons.append(AMPM_MISSING)
    r.reasons.extend(x for x in date_reasons if x not in r.reasons)

    # Ambiguous timezone abbreviation: one candidate per meaning.
    if abbrev in TZ_ABBREV_MULTI and "tz_abbrev" not in policies:
        r.reasons.append(TZ_ABBREV_AMBIGUOUS)
        for label, d in dates:
            for _, t in times:
                for name, hours in TZ_ABBREV_MULTI[abbrev]:
                    cand_zone = _offset_tz(hours)
                    r.candidates.append(Candidate(
                        f"{label} {t.isoformat()} {abbrev.upper()} = {name} (UTC{hours:+g})",
                        _iso(datetime.combine(d, t, tzinfo=cand_zone))))
        r.status = "ambiguous"
        return

    instants = []
    for label, d in dates:
        for tlabel, t in times:
            naive = datetime.combine(d, t)
            resolved = _resolve_local(r, naive, zone, zone_label, policies)
            for cand_label, instant in resolved:
                full = f"{label} {t.isoformat()}{(' ' + tlabel) if tlabel else ''} {zone_label}"
                if cand_label:
                    full += f" ({cand_label})"
                instants.append((full, instant))
    if len(instants) == 1 and not r.reasons:
        r.status, r.utc = "resolved", _iso(instants[0][1])
        r.trace.append(f"resolved: {instants[0][0]} = {r.utc}")
    else:
        r.status = "ambiguous"
        r.candidates = [Candidate(label, _iso(instant)) for label, instant in instants]
        r.trace.append(f"{len(instants)} candidate(s); refusing to guess")


def _parse_policy_time(value: str) -> time:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", str(value))
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise _Fail("invalid", INVALID_TIME, f"bad policy time: {value!r}")
    return time(int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))


def _resolve_local(r, naive: datetime, zone, zone_label: str, policies):
    """Attach a zone to a wall time, detecting DST gaps and folds.

    Returns [(label, aware datetime)]; label is '' for an ordinary time.
    A gap/fold appends its reason code unless a policy resolves it.
    """
    if isinstance(zone, timezone):  # fixed offset: no DST, always unique
        return [("", naive.replace(tzinfo=zone))]
    options = []
    for fold in (0, 1):
        aware = naive.replace(tzinfo=zone, fold=fold)
        roundtrip = aware.astimezone(timezone.utc).astimezone(zone)
        if roundtrip.replace(tzinfo=None) == naive and \
                roundtrip.utcoffset() == aware.utcoffset():
            if all(aware.utcoffset() != o.utcoffset() for o in options):
                options.append(aware)
    if len(options) == 1:
        return [("", options[0])]
    if len(options) == 2:  # fall-back fold: the wall time happens twice
        if policies.get("dst_fold") in ("earlier", "later"):
            r.assumptions.append(f"policy dst_fold={policies['dst_fold']} applied")
            pick = options[0] if policies["dst_fold"] == "earlier" else options[1]
            return [("", pick)]
        if DST_FOLD not in r.reasons:
            r.reasons.append(DST_FOLD)
        r.trace.append(f"{naive} occurs twice in {zone_label} (DST fall-back)")
        return [("first occurrence, DST still on", options[0]),
                ("second occurrence, DST off", options[1])]
    # Spring-forward gap: the wall time never happens.
    before = naive.replace(tzinfo=zone, fold=0)
    after = naive.replace(tzinfo=zone, fold=1)
    gap = abs((after.utcoffset() - before.utcoffset()).total_seconds())
    if policies.get("dst_gap") in ("shift_forward", "shift_back"):
        r.assumptions.append(f"policy dst_gap={policies['dst_gap']} applied")
        delta = timedelta(seconds=gap if policies["dst_gap"] == "shift_forward" else -gap)
        shifted = (naive + delta).replace(tzinfo=zone)
        return [("", shifted)]
    if DST_GAP not in r.reasons:
        r.reasons.append(DST_GAP)
    r.trace.append(f"{naive} does not exist in {zone_label} (DST spring-forward)")
    fwd = (naive + timedelta(seconds=gap)).replace(tzinfo=zone)
    back = (naive - timedelta(seconds=gap)).replace(tzinfo=zone)
    return [("shifted forward past the gap", fwd),
            ("shifted back before the gap", back)]


def _checked_date(r, year: int, month: int, day: int) -> date:
    if not MIN_YEAR <= year <= MAX_YEAR:
        raise _Fail("unsupported", YEAR_OUT_OF_RANGE,
                    f"year {year} outside supported {MIN_YEAR}-{MAX_YEAR}")
    try:
        return date(year, month, day)
    except ValueError:
        raise _Fail("invalid", INVALID_DATE,
                    f"{year}-{month:02d}-{day:02d} is not a real calendar date")


def _parse_date(r, work: str, ref_local: datetime, policies):
    """Return ([(label, date)], [reason codes], preserve_reference_time)."""
    today = ref_local.date()

    def leftover(s: str) -> None:
        words = [w.strip(",.") for w in s.split()]
        unknown = [w for w in words if w and w not in FILLER]
        if unknown:
            raise _Fail("unsupported", UNKNOWN_TOKEN,
                        f"unrecognised token(s): {', '.join(unknown)}")

    # Optional leading weekday, cross-checked against an absolute date.
    stated_weekday = None
    m = re.match(r"\s*(" + "|".join(sorted(WEEKDAYS, key=len, reverse=True)) + r")\b,?\s+", work)
    rest_after_weekday = work[m.end():] if m else work
    if m and re.search(r"\d", rest_after_weekday):
        stated_weekday = WEEKDAYS[m.group(1)]
        work = " " + rest_after_weekday
        r.trace.append(f"stated weekday: {m.group(1)}")

    def check_weekday(d: date) -> None:
        if stated_weekday is not None and d.weekday() != stated_weekday:
            raise _Fail("invalid", WEEKDAY_MISMATCH,
                        f"{d.isoformat()} is a {d.strftime('%A')}, not the stated weekday")


    # ---- Japanese phrases --------------------------------------------------
    # Interval expressions: a span, never an instant.
    m = re.search(r"(今週中|来週中|今月中|来月中|今日中|明日中)", work)
    if m:
        leftover(work[:m.start()] + " " + work[m.end():])
        monday = today - timedelta(days=today.weekday())
        first = date(today.year, today.month, 1)
        next_first = date(today.year + (today.month == 12), today.month % 12 + 1, 1)
        spans = {
            "今週中": (today, monday + timedelta(days=7)),
            "来週中": (monday + timedelta(days=7), monday + timedelta(days=14)),
            "今月中": (today, next_first),
            "来月中": (next_first,
                       date(next_first.year + (next_first.month == 12),
                            next_first.month % 12 + 1, 1)),
            "今日中": (today, today + timedelta(days=1)),
            "明日中": (today + timedelta(days=1), today + timedelta(days=2)),
        }
        start_d, end_d = spans[m.group(1)]
        r._interval = (f"{m.group(1)} = [{start_d.isoformat()}, {end_d.isoformat()})",
                       start_d, end_d)
        r.trace.append(f"interval: {m.group(1)}")
        return [(m.group(1), start_d)], [], False

    # Japanese relative durations: 3営業日後 / 営業日3日後 / 3日後 / 2週間後 ...
    m = re.search(r"(?:(\d+)\s*営業日後|営業日\s*(\d+)\s*日後)", work)
    if m:
        n = int(m.group(1) or m.group(2))
        leftover(work[:m.start()] + " " + work[m.end():])
        if n > MAX_RELATIVE:
            raise _Fail("invalid", OUT_OF_RANGE, f"relative amount {n} is out of range")
        d = _add_business_days(r, today, n)
        return [(f"{n}営業日後 = {d.isoformat()}", d)], [], True
    m = re.search(r"(\d+)\s*(時間後|分後|日後|週間後|か月後|ヶ月後|ヵ月後|年後)", work)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        leftover(work[:m.start()] + " " + work[m.end():])
        if n > MAX_RELATIVE:
            raise _Fail("invalid", OUT_OF_RANGE, f"relative amount {n} is out of range")
        if unit in ("時間後", "分後"):
            delta = timedelta(hours=n) if unit == "時間後" else timedelta(minutes=n)
            r._elapsed = ref_local.astimezone(timezone.utc) + delta
            r.assumptions.append(f"'{n}{unit}' is elapsed time, not wall-clock")
            return [(f"{n}{unit}", today)], [], False
        if unit == "日後":
            d = today + timedelta(days=n)
        elif unit == "週間後":
            d = today + timedelta(weeks=n)
        elif unit == "年後":
            d = _add_months(r, today, 12 * n)
        else:
            d = _add_months(r, today, n)
        r.assumptions.append(f"'{n}{unit}' is calendar (wall-clock) arithmetic in {r.tz}")
        return [(f"{n}{unit} = {d.isoformat()}", d)], [], True

    # Japanese absolute dates: 2026年12月20日 / 12月20日 (year omitted)
    m = re.search(r"(\d{4})年\s*(\d{1,2})月\s*(\d{1,2})日", work)
    if m:
        leftover(work[:m.start()] + " " + work[m.end():])
        d = _checked_date(r, int(m.group(1)), int(m.group(2)), int(m.group(3)))
        check_weekday(d)
        return [(d.isoformat(), d)], [], False
    m = re.search(r"(\d{1,2})月\s*(\d{1,2})日", work)
    if m:
        leftover(work[:m.start()] + " " + work[m.end():])
        month, day = int(m.group(1)), int(m.group(2))
        cands = []
        for y in (today.year, today.year + 1):
            try:
                cands.append((f"{y}-{month:02d}-{day:02d} (year omitted)",
                              date(y, month, day)))
            except ValueError:
                pass
        if not cands:
            raise _Fail("invalid", INVALID_DATE, f"{month}月{day}日 never occurs")
        if policies.get("year_omitted") in ("this_year", "next_year"):
            pick = cands[0] if policies["year_omitted"] == "this_year" else cands[-1]
            r.assumptions.append(f"policy year_omitted={policies['year_omitted']} applied")
            return [pick], [], False
        return cands, [YEAR_OMITTED], False

    # 今日 / 明日 / 明後日 / 昨日
    m = re.search(r"(一昨日|明後日|今日|明日|昨日)", work)
    if m:
        leftover(work[:m.start()] + " " + work[m.end():])
        offset = {"一昨日": -2, "昨日": -1, "今日": 0, "明日": 1, "明後日": 2}[m.group(1)]
        d = today + timedelta(days=offset)
        r.trace.append(f"{m.group(1)} = {d.isoformat()} in {r.tz}")
        return [(f"{m.group(1)} {d.isoformat()}", d)], [], False

    # 月末 / 来月末 / 年末
    m = re.search(r"(来月末|月末|年末)", work)
    if m:
        leftover(work[:m.start()] + " " + work[m.end():])
        if m.group(1) == "年末":
            d = date(today.year, 12, 31)
        else:
            base = today
            if m.group(1) == "来月末":
                base = date(today.year + (today.month == 12), today.month % 12 + 1, 1)
            nxt = date(base.year + (base.month == 12), base.month % 12 + 1, 1)
            d = nxt - timedelta(days=1)
        r.trace.append(f"{m.group(1)} = {d.isoformat()}")
        return [(f"{m.group(1)} {d.isoformat()}", d)], [], False

    # Week + weekday, Japanese or mixed: 来週金曜 / 今週金曜日 / 来週 Friday
    jp_weekday = {"月": 0, "火": 1, "水": 2, "木": 3, "金": 4, "土": 5, "日": 6}
    m = re.search(r"(再来週|来週|今週|先週)?\s*([月火水木金土日])曜日?", work)
    mixed = None
    if not m:
        mixed = re.search(r"(再来週|来週|今週|先週)\s*(" +
                          "|".join(sorted(WEEKDAYS, key=len, reverse=True)) + r")\b", work)
        m = mixed
    if m:
        leftover(work[:m.start()] + " " + work[m.end():])
        qualifier = m.group(1)
        weekday = WEEKDAYS[m.group(2)] if mixed else jp_weekday[m.group(2)]
        monday = today - timedelta(days=today.weekday())
        this_week = monday + timedelta(days=weekday)
        label = m.group(0).strip()
        if qualifier in ("来週", "再来週", "先週"):
            weeks = {"先週": -1, "来週": 1, "再来週": 2}[qualifier]
            d = this_week + timedelta(weeks=weeks)
            r.assumptions.append("week runs Monday-Sunday; 来週 = the following "
                                 "calendar week, not 'the next occurrence'")
            return [(f"{label} = {d.isoformat()}", d)], [], False
        if qualifier == "今週":
            if this_week < today:
                return [(f"{label} = {this_week.isoformat()} (already past)", this_week),
                        (f"{label} = {(this_week + timedelta(days=7)).isoformat()} "
                         "(next week)", this_week + timedelta(days=7))], \
                    [THIS_WEEKDAY_PAST], False
            r.assumptions.append("week runs Monday-Sunday for 今週")
            return [(f"{label} = {this_week.isoformat()}", this_week)], [], False
        cands = []
        if this_week >= today:
            cands.append((f"{label} = {this_week.isoformat()} (this week)", this_week))
        cands.append((f"{label} = {(this_week + timedelta(days=7)).isoformat()} "
                      "(next week)", this_week + timedelta(days=7)))
        if len(cands) == 1:
            return cands, [], False
        return cands, [WEEKDAY_AMBIGUOUS], False

    # Relative duration: "in 3 days" / "in 48 hours" / "in 3 business days"
    m = re.search(r"\bin\s+(-?\d+)\s+(business\s+days?|minutes?|hours?|days?|weeks?|months?|years?)\b", work)
    if m:
        n, unit = int(m.group(1)), re.sub(r"\s+", " ", m.group(2))
        leftover(work[:m.start()] + " " + work[m.end():])
        if n < 0 or n > MAX_RELATIVE:
            raise _Fail("invalid", OUT_OF_RANGE, f"relative amount {n} is out of range")
        r.trace.append(f"relative: in {n} {unit}")
        if unit.startswith(("minute", "hour")):
            # Elapsed time: exact duration from the reference instant.
            delta = timedelta(minutes=n) if unit.startswith("minute") else timedelta(hours=n)
            r._elapsed = ref_local.astimezone(timezone.utc) + delta
            r.assumptions.append(f"'in {n} {unit}' is elapsed time, not wall-clock")
            return [(f"in {n} {unit}", today)], [], False
        if unit.startswith("business"):
            d = _add_business_days(r, today, n)
            return [(f"in {n} business days = {d.isoformat()}", d)], [], True
        if unit.startswith("day"):
            d = today + timedelta(days=n)
        elif unit.startswith("week"):
            d = today + timedelta(weeks=n)
        elif unit.startswith("month"):
            d = _add_months(r, today, n)
        else:
            d = _add_months(r, today, 12 * n)
        r.assumptions.append(
            f"'in {n} {unit}' is calendar (wall-clock) arithmetic in {r.tz}")
        return [(f"in {n} {unit} = {d.isoformat()}", d)], [], True

    # ISO date
    m = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", work)
    if m:
        leftover(work[:m.start()] + " " + work[m.end():])
        d = _checked_date(r, int(m.group(1)), int(m.group(2)), int(m.group(3)))
        check_weekday(d)
        return [(d.isoformat(), d)], [], False

    # Month-name dates: "dec 20, 2026" / "20 december 2026" / "dec 20"
    month_alt = "|".join(sorted(MONTHS, key=len, reverse=True))
    m = re.search(rf"\b({month_alt})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(\d{{4}}))?\b", work) or \
        re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({month_alt})\.?(?:,?\s+(\d{{4}}))?\b", work)
    if m:
        leftover(work[:m.start()] + " " + work[m.end():])
        if m.group(1) in MONTHS:
            month, day, year = MONTHS[m.group(1)], int(m.group(2)), m.group(3)
        else:
            day, month, year = int(m.group(1)), MONTHS[m.group(2)], m.group(3)
        if year:
            d = _checked_date(r, int(year), month, day)
            check_weekday(d)
            return [(d.isoformat(), d)], [], False
        # Year omitted: this year or next is a genuine ambiguity.
        cands = []
        for y in (today.year, today.year + 1):
            try:
                cands.append((f"{y}-{month:02d}-{day:02d} (year omitted)", date(y, month, day)))
            except ValueError:
                pass
        if not cands:
            raise _Fail("invalid", INVALID_DATE, f"month {month} day {day} never occurs")
        if policies.get("year_omitted") in ("this_year", "next_year"):
            pick = cands[0] if policies["year_omitted"] == "this_year" else cands[-1]
            r.assumptions.append(f"policy year_omitted={policies['year_omitted']} applied")
            return [pick], [], False
        return cands, [YEAR_OMITTED], False

    # Numeric date: "03/04/2026"
    m = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b", work)
    if m:
        leftover(work[:m.start()] + " " + work[m.end():])
        a, b, year = int(m.group(1)), int(m.group(2)), m.group(3)
        if len(year) == 2:
            raise _Fail("unsupported", TWO_DIGIT_YEAR,
                        "two-digit years are refused; write the full year")
        year = int(year)
        readings = []
        if a <= 12 and b <= 31:
            readings.append(("month/day/year", _checked_date(r, year, a, b)))
        if b <= 12 and a <= 31 and a != b:
            readings.append(("day/month/year", _checked_date(r, year, b, a)))
        if not readings:
            raise _Fail("invalid", INVALID_DATE, f"{a}/{b}/{year} is not a real date either way")
        if len(readings) == 1:
            r.assumptions.append(f"numeric date read as {readings[0][0]} (only valid reading)")
            check_weekday(readings[0][1])
            return [(readings[0][1].isoformat(), readings[0][1])], [], False
        if policies.get("date_order") in ("MDY", "DMY"):
            pick = readings[0] if policies["date_order"] == "MDY" else readings[1]
            r.assumptions.append(f"policy date_order={policies['date_order']} applied")
            return [(pick[1].isoformat(), pick[1])], [], False
        return [(f"{d.isoformat()} ({label})", d) for label, d in readings], \
            [DATE_ORDER_AMBIGUOUS], False

    # today / tomorrow / yesterday
    m = re.search(r"\b(today|tomorrow|yesterday)\b", work)
    if m:
        leftover(work[:m.start()] + " " + work[m.end():])
        offset = {"today": 0, "tomorrow": 1, "yesterday": -1}[m.group(1)]
        d = today + timedelta(days=offset)
        r.trace.append(f"{m.group(1)} = {d.isoformat()} in {r.tz}")
        return [(f"{m.group(1)} {d.isoformat()}", d)], [], False

    # end of month / year
    m = re.search(r"\bend of (month|quarter|year)\b", work)
    if m:
        leftover(work[:m.start()] + " " + work[m.end():])
        if m.group(1) == "year":
            d = date(today.year, 12, 31)
        elif m.group(1) == "quarter":
            q_end_month = (today.month - 1) // 3 * 3 + 3
            nxt = date(today.year + (q_end_month == 12), q_end_month % 12 + 1, 1)
            d = nxt - timedelta(days=1)
        else:
            nxt = date(today.year + (today.month == 12), today.month % 12 + 1, 1)
            d = nxt - timedelta(days=1)
        r.trace.append(f"end of {m.group(1)} = {d.isoformat()}")
        return [(f"end of {m.group(1)} {d.isoformat()}", d)], [], False

    # Weekday phrases: next/this/last/bare weekday
    m = re.search(r"\b(next|this|last)?\s*(" +
                  "|".join(sorted(WEEKDAYS, key=len, reverse=True)) + r")\b", work)
    if m:
        leftover(work[:m.start()] + " " + work[m.end():])
        qualifier, weekday = m.group(1), WEEKDAYS[m.group(2)]
        ahead = (weekday - today.weekday()) % 7
        nearest = today + timedelta(days=ahead if ahead else 7)  # strictly future
        if qualifier == "next":
            if policies.get("next_weekday") in ("nearest", "following_week"):
                d = nearest if policies["next_weekday"] == "nearest" \
                    else nearest + timedelta(days=7)
                r.assumptions.append(f"policy next_weekday={policies['next_weekday']} applied")
                return [(f"next {m.group(2)} = {d.isoformat()}", d)], [], False
            return [(f"next {m.group(2)} = {nearest.isoformat()} (nearest)",
                     nearest),
                    (f"next {m.group(2)} = {(nearest + timedelta(days=7)).isoformat()} "
                     "(following week)", nearest + timedelta(days=7))], \
                [NEXT_WEEKDAY_AMBIGUOUS], False
        if qualifier == "this":
            monday = today - timedelta(days=today.weekday())
            d = monday + timedelta(days=weekday)
            if d < today:
                return [(f"this {m.group(2)} = {d.isoformat()} (already past)", d),
                        (f"this {m.group(2)} = {(d + timedelta(days=7)).isoformat()} "
                         "(next week)", d + timedelta(days=7))], \
                    [THIS_WEEKDAY_PAST], False
            r.assumptions.append("week runs Monday-Sunday for 'this <weekday>'")
            return [(f"this {m.group(2)} = {d.isoformat()}", d)], [], False
        if qualifier == "last":
            back = (today.weekday() - weekday) % 7 or 7
            d = today - timedelta(days=back)
            return [(f"last {m.group(2)} = {d.isoformat()}", d)], [], False
        # Bare weekday: this week's or next week's?
        monday = today - timedelta(days=today.weekday())
        this_week = monday + timedelta(days=weekday)
        cands = []
        if this_week >= today:
            cands.append((f"{m.group(2)} = {this_week.isoformat()} (this week)", this_week))
        cands.append((f"{m.group(2)} = {(this_week + timedelta(days=7)).isoformat()} "
                      "(next week)", this_week + timedelta(days=7)))
        if len(cands) == 1:
            return cands, [], False
        return cands, [WEEKDAY_AMBIGUOUS], False

    leftover(work)
    # Nothing but (maybe) a time of day was given.
    raise _Fail("ambiguous", DATE_OMITTED,
                "a time with no date: today or tomorrow cannot be assumed")


def _add_months(r, d: date, months: int) -> date:
    total = d.year * 12 + (d.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    if not MIN_YEAR <= year <= MAX_YEAR:
        raise _Fail("unsupported", YEAR_OUT_OF_RANGE,
                    f"result year {year} outside supported {MIN_YEAR}-{MAX_YEAR}")
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    last_day = (nxt - timedelta(days=1)).day
    if d.day > last_day:
        r.warnings.append(
            f"{MONTH_END_CLAMP}: {d.isoformat()} + {months} month(s) clamped to "
            f"{year}-{month:02d}-{last_day:02d} (target month is shorter)")
        return date(year, month, last_day)
    return date(year, month, d.day)


def _add_business_days(r, today: date, n: int) -> date:
    """Add n business days; counting starts the day after ``today``.

    Weekends are always skipped.  A JP/US calendar (and any caller-supplied
    extra holidays) is skipped only when explicitly selected -- the choice
    is recorded in the assumptions either way, so 'no calendar' is never
    a silent default.
    """
    calendar = getattr(r, "_calendar", None)
    extra = getattr(r, "_extra_holidays", set())
    if calendar:
        r.assumptions.append(
            f"business days use the {calendar} holiday calendar "
            f"(statutory rules, {CALENDAR_MIN_YEAR}-{CALENDAR_MAX_YEAR}; "
            "one-off closures not included), counting starts the day after "
            "the reference date")
    else:
        r.assumptions.append(
            "business days skip Saturday/Sunday only; no holiday calendar applied, "
            "counting starts the day after the reference date")
    if extra:
        r.assumptions.append(
            f"{len(extra)} caller-supplied holiday(s) also skipped")
    if n == 0:
        r.assumptions.append(
            "0 business days = the reference date itself, even if it is a "
            "weekend or holiday")
        return today
    d, remaining, skipped = today, n, []
    while remaining > 0:
        d += timedelta(days=1)
        if calendar and not CALENDAR_MIN_YEAR <= d.year <= CALENDAR_MAX_YEAR:
            raise _Fail("unsupported", YEAR_OUT_OF_RANGE,
                        f"{calendar} holiday calendar covers "
                        f"{CALENDAR_MIN_YEAR}-{CALENDAR_MAX_YEAR}; {d} is outside")
        if d.weekday() >= 5:
            continue
        name = holiday_name(calendar, d) if calendar else None
        if name or d in extra:
            skipped.append(f"{d.isoformat()} {name or 'caller-supplied holiday'}")
            continue
        remaining -= 1
    if skipped:
        r.trace.append("skipped holiday(s): " + "; ".join(skipped))
    return d
