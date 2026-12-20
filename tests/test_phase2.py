"""Phase-2 golden corpus: JP/US holidays, Japanese phrases, and the
remaining adversarial cases from the design catalogue (section 7).

Holiday expectations are the published 2026/2027 lists (Cabinet Office
for JP; OPM federal schedule for US), written out in full so a rule
change that shifts any date fails loudly.
Reference: Friday 2026-12-18 03:00 JST unless a test says otherwise."""

import random
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from promise_parser import parse  # noqa: E402
from promise_parser.holidays import jp_holidays, us_holidays  # noqa: E402

REF = datetime.fromisoformat("2026-12-18T03:00:00+09:00")  # Friday


def p(text, **kw):
    return parse(text, kw.pop("reference", REF),
                 tz=kw.pop("tz", "Asia/Tokyo"), **kw)


def ref(iso):
    return datetime.fromisoformat(iso)


class TestHolidayCalendars(unittest.TestCase):
    def test_jp_2026_matches_cabinet_office_list(self):
        self.assertEqual(sorted(str(d) for d in jp_holidays(2026)), [
            "2026-01-01", "2026-01-12", "2026-02-11", "2026-02-23",
            "2026-03-20", "2026-04-29", "2026-05-03", "2026-05-04",
            "2026-05-05", "2026-05-06",  # substitute for Sunday May 3
            "2026-07-20", "2026-08-11",
            "2026-09-21", "2026-09-22",  # citizens' holiday
            "2026-09-23", "2026-10-12", "2026-11-03", "2026-11-23"])

    def test_jp_2027_substitute_after_sunday_equinox(self):
        days = jp_holidays(2027)
        self.assertIn("Vernal Equinox", days[ref("2027-03-21").date()])
        self.assertIn("Substitute", days[ref("2027-03-22").date()])

    def test_us_2026_matches_opm_list(self):
        self.assertEqual(sorted(str(d) for d in us_holidays(2026)), [
            "2026-01-01", "2026-01-19", "2026-02-16", "2026-05-25",
            "2026-06-19",
            "2026-07-03",  # Independence Day observed (Jul 4 is Saturday)
            "2026-09-07", "2026-10-12", "2026-11-11",
            "2026-11-26",  # Thanksgiving, 4th Thursday
            "2026-12-25"])

    def test_us_2027_observed_shifts(self):
        days = sorted(str(d) for d in us_holidays(2027))
        for observed in ("2027-06-18", "2027-07-05", "2027-12-24"):
            self.assertIn(observed, days)


class TestBusinessDaysWithCalendar(unittest.TestCase):
    def test_jp_golden_week(self):
        # Fri May 1 + 3 JP business days: May 4/5 holidays, May 6 substitute,
        # so Thu 7, Fri 8, Mon 11.
        r = p("in 3 business days", calendar="JP",
              reference=ref("2026-05-01T03:00:00+09:00"))
        self.assertEqual(r.utc, "2026-05-10T18:00:00Z")  # May 11 03:00 JST
        self.assertTrue(any("skipped holiday" in t for t in r.trace))

    def test_jp_citizens_holiday_week(self):
        # Fri Sep 18 + 1: Mon 21, Tue 22 (citizens'), Wed 23 are holidays.
        r = p("in 1 business days", calendar="JP",
              reference=ref("2026-09-18T03:00:00+09:00"))
        self.assertEqual(r.utc, "2026-09-23T18:00:00Z")  # Sep 24 03:00 JST

    def test_us_thanksgiving_friday_is_a_business_day(self):
        # Day after Thanksgiving is NOT a federal holiday.
        r = p("in 1 business days", calendar="US",
              reference=ref("2026-11-25T12:00:00-05:00"), tz="America/New_York")
        self.assertEqual(r.utc, "2026-11-27T17:00:00Z")  # Fri Nov 27 noon EST

    def test_us_observed_independence_day(self):
        r = p("in 1 business days", calendar="US",
              reference=ref("2026-07-02T12:00:00-04:00"), tz="America/New_York")
        self.assertEqual(r.utc, "2026-07-06T16:00:00Z")  # Mon Jul 6 noon EDT

    def test_no_calendar_means_weekends_only_and_says_so(self):
        r = p("in 1 business days", reference=ref("2026-09-18T03:00:00+09:00"))
        self.assertEqual(r.utc, "2026-09-20T18:00:00Z")  # Mon Sep 21
        self.assertTrue(any("no holiday calendar" in a for a in r.assumptions))

    def test_caller_supplied_holiday(self):
        r = p("in 1 business days", holidays=["2026-12-21"])
        self.assertEqual(r.utc, "2026-12-21T18:00:00Z")  # Tue Dec 22 03:00 JST

    def test_start_on_weekend_and_zero(self):
        sat = ref("2026-12-19T03:00:00+09:00")
        self.assertEqual(p("in 1 business days", reference=sat).utc,
                         "2026-12-20T18:00:00Z")  # Mon Dec 21
        r0 = p("in 0 business days", reference=sat)
        self.assertEqual(r0.utc, "2026-12-18T18:00:00Z")  # the Saturday itself
        self.assertTrue(any("0 business days" in a for a in r0.assumptions))

    def test_calendar_outside_claimed_range_refused(self):
        r = p("in 5 business days", calendar="JP",
              reference=ref("2030-12-27T03:00:00+09:00"))
        self.assertEqual(r.status, "unsupported")
        self.assertIn("YEAR_OUT_OF_RANGE", r.reasons)

    def test_unknown_calendar_refused(self):
        self.assertEqual(p("in 1 business days", calendar="FR").status,
                         "unsupported")

    def test_business_day_monotonicity(self):
        instants = [p(f"in {n} business days", calendar="JP").utc
                    for n in range(0, 15)]
        self.assertEqual(instants, sorted(instants))
        self.assertEqual(len(set(instants)), len(instants))


class TestJapanese(unittest.TestCase):
    def test_week_weekday_is_unambiguous(self):
        # Reference is Friday Dec 18; 来週金曜 is next week's Friday.
        self.assertEqual(p("来週金曜の午後3時まで").utc, "2026-12-25T06:00:00Z")
        self.assertEqual(p("今週金曜 午後3時").utc, "2026-12-18T06:00:00Z")
        self.assertEqual(p("再来週金曜日 午後3時").utc, "2027-01-01T06:00:00Z")
        self.assertEqual(p("先週金曜 午後3時").utc, "2026-12-11T06:00:00Z")

    def test_bare_weekday_ambiguous(self):
        r = p("金曜 午後3時")
        self.assertEqual(r.status, "ambiguous")
        self.assertIn("WEEKDAY_AMBIGUOUS", r.reasons)
        self.assertEqual([c.utc for c in r.candidates],
                         ["2026-12-18T06:00:00Z", "2026-12-25T06:00:00Z"])

    def test_relative_days(self):
        self.assertEqual(p("明日 午後3時").utc, "2026-12-19T06:00:00Z")
        self.assertEqual(p("明後日 15時").utc, "2026-12-20T06:00:00Z")
        self.assertEqual(p("今日 15時30分").utc, "2026-12-18T06:30:00Z")
        self.assertEqual(p("3日後").utc, "2026-12-20T18:00:00Z")
        self.assertEqual(p("48時間後").utc, "2026-12-19T18:00:00Z")

    def test_ampm_boundaries(self):
        self.assertEqual(p("明日 午前12時").utc, "2026-12-18T15:00:00Z")  # 00:00
        self.assertEqual(p("明日 午後12時").utc, "2026-12-19T03:00:00Z")  # 12:00
        self.assertEqual(p("明日 正午").utc, "2026-12-19T03:00:00Z")
        r = p("明日 3時")
        self.assertEqual((r.status, "AMPM_MISSING" in r.reasons),
                         ("ambiguous", True))
        self.assertEqual(p("明日 24時").utc, "2026-12-19T15:00:00Z")
        self.assertEqual(p("明日 25時").status, "invalid")
        self.assertEqual(p("明日 午後13時").status, "invalid")

    def test_absolute_and_year_omitted(self):
        self.assertEqual(p("2026年12月20日 午後3時").utc, "2026-12-20T06:00:00Z")
        r = p("12月20日 15時")
        self.assertEqual(r.status, "ambiguous")
        self.assertIn("YEAR_OMITTED", r.reasons)
        r2 = p("12月20日 15時", policies={"year_omitted": "this_year"})
        self.assertEqual(r2.utc, "2026-12-20T06:00:00Z")

    def test_month_end_and_business_days(self):
        self.assertEqual(p("月末 17時").utc, "2026-12-31T08:00:00Z")
        self.assertEqual(p("営業日3日後").utc, "2026-12-22T18:00:00Z")
        self.assertEqual(p("3営業日後", calendar="JP").utc, "2026-12-22T18:00:00Z")

    def test_interval_expressions(self):
        r = p("今週中")
        self.assertEqual(r.status, "ambiguous")
        self.assertIn("INTERVAL_EXPRESSION", r.reasons)
        self.assertEqual(r.interval,
                         ["2026-12-17T15:00:00Z", "2026-12-20T15:00:00Z"])
        r = p("来月中")
        self.assertEqual(r.interval,
                         ["2026-12-31T15:00:00Z", "2027-01-31T15:00:00Z"])
        self.assertEqual(p("今週中 午後3時").status, "invalid")

    def test_mixed_language_and_fullwidth(self):
        self.assertEqual(p("来週 Friday 3pm JST").utc, "2026-12-25T06:00:00Z")
        r = p("２０２６年１２月２０日 １５時")
        self.assertEqual(r.utc, "2026-12-20T06:00:00Z")

    def test_japanese_only_no_digits(self):
        # Date-only 明日 is an interval, not an empty-input error.
        r = p("明日")
        self.assertEqual(r.status, "ambiguous")
        self.assertIn("DATE_ONLY", r.reasons)


class TestAdversarialPhase2(unittest.TestCase):
    def test_southern_hemisphere_dst(self):
        # Sydney: DST ends Sun Apr 5 2026 (03:00 -> 02:00), starts Oct 4.
        r = p("Apr 5, 2026 2:30am Australia/Sydney")
        self.assertIn("DST_FOLD", r.reasons)
        r = p("Oct 4, 2026 2:30am Australia/Sydney")
        self.assertIn("DST_GAP", r.reasons)
        # Auckland: DST starts Sun Sep 27 2026 (02:00 -> 03:00).
        r = p("Sep 27, 2026 2:30am Pacific/Auckland")
        self.assertIn("DST_GAP", r.reasons)

    def test_lord_howe_half_hour_shift(self):
        # Lord Howe shifts only 30 minutes: Apr 5 2026 02:00 -> 01:30.
        r = p("Apr 5, 2026 1:45am Australia/Lord_Howe")
        self.assertIn("DST_FOLD", r.reasons)
        a, b = (datetime.fromisoformat(c.utc.replace("Z", "+00:00"))
                for c in r.candidates)
        self.assertEqual(b - a, timedelta(minutes=30))

    def test_fractional_offsets_and_date_line(self):
        # Chatham is UTC+13:45 in January (DST).
        self.assertEqual(p("Jan 15, 2026 15:00 Pacific/Chatham").utc,
                         "2026-01-15T01:15:00Z")
        self.assertEqual(p("Dec 20, 2026 15:00 Pacific/Apia").utc,
                         "2026-12-20T02:00:00Z")  # UTC+13 (Samoa abolished DST in 2021)
        self.assertEqual(p("Dec 20, 2026 15:00 +08:45").utc,
                         "2026-12-20T06:15:00Z")
        self.assertEqual(p("Dec 20, 2026 15:00 -13:00").status, "invalid")

    def test_more_ambiguous_abbreviations(self):
        for abbrev, count in (("IST", 3), ("BST", 2), ("AST", 2)):
            r = p(f"Dec 20, 2026 15:00 {abbrev}")
            self.assertEqual((r.status, len(r.candidates)),
                             ("ambiguous", count), abbrev)
        r = p("Dec 20, 2026 15:00 IST", policies={"tz_abbrev": "5.5"})
        self.assertEqual(r.utc, "2026-12-20T09:30:00Z")  # India reading

    def test_hostile_text(self):
        self.assertEqual(p("🎉🎉🎉").status, "invalid")
        # Cyrillic С homoglyph must not be read as CST.
        self.assertEqual(p("Dec 20, 2026 15:00 СST").status, "unsupported")
        self.assertEqual(p("(Dec 20, 2026 3pm").status, "unsupported")
        self.assertEqual(p("next next Friday 3pm").status, "unsupported")
        self.assertEqual(p("tomorrow yesterday 3pm").status, "unsupported")

    def test_calendar_arithmetic_edges(self):
        r = p("in 1 year", reference=ref("2028-02-29T03:00:00+09:00"))
        self.assertEqual(r.utc, "2029-02-27T18:00:00Z")  # clamped to Feb 28
        self.assertTrue(any("MONTH_END_CLAMP" in w for w in r.warnings))
        r = p("in 1 month", reference=ref("2026-03-31T03:00:00+09:00"))
        self.assertEqual(r.utc, "2026-04-29T18:00:00Z")  # Apr 30
        self.assertEqual(p("end of quarter 17:00").utc, "2026-12-31T08:00:00Z")

    def test_this_weekday_already_past(self):
        r = p("this Friday 3pm", reference=ref("2026-12-19T03:00:00+09:00"))
        self.assertEqual(r.status, "ambiguous")
        self.assertIn("THIS_WEEKDAY_PAST", r.reasons)

    def test_roundtrip_wall_clock(self):
        from zoneinfo import ZoneInfo
        for zone in ("Asia/Tokyo", "America/New_York", "Australia/Sydney",
                     "Pacific/Chatham", "Europe/London"):
            r = p(f"Jun 15, 2026 15:04 {zone}")
            self.assertEqual(r.status, "resolved", zone)
            local = datetime.fromisoformat(
                r.utc.replace("Z", "+00:00")).astimezone(ZoneInfo(zone))
            self.assertEqual((local.hour, local.minute), (15, 4), zone)

    def test_fuzz_japanese_never_crashes(self):
        rng = random.Random(20261220)
        alphabet = "今日明日来週金曜午後時分営業日月末まで0123456789 ："
        for _ in range(500):
            text = "".join(rng.choice(alphabet)
                           for _ in range(rng.randrange(0, 30)))
            r = p(text)
            self.assertIn(r.status,
                          ("resolved", "ambiguous", "invalid", "unsupported"))


if __name__ == "__main__":
    unittest.main()
