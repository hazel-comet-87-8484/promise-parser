"""Golden-corpus tests.  Reference: Friday 2026-12-18 03:00 JST
(= 2026-12-17T18:00:00Z) unless a test says otherwise.
2026-12-18 is a Friday; 2026-12-19 Saturday; 2026-12-25 Friday."""

import json
import random
import string
import subprocess
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from promise_parser import parse  # noqa: E402

REF = datetime(2026, 12, 18, 3, 0, tzinfo=timezone.utc).astimezone(
    __import__("zoneinfo").ZoneInfo("Asia/Tokyo"))  # 2026-12-18 12:00 JST Fri
# Use an explicit, easy-to-audit reference instead:
REF = datetime.fromisoformat("2026-12-18T03:00:00+09:00")  # Friday 03:00 JST


def p(text, **kw):
    return parse(text, kw.pop("reference", REF), tz=kw.pop("tz", "Asia/Tokyo"), **kw)


class TestResolved(unittest.TestCase):
    def test_absolute_with_abbrev(self):
        r = p("Dec 20, 2026 3pm JST")
        self.assertEqual((r.status, r.utc), ("resolved", "2026-12-20T06:00:00Z"))

    def test_iso_24h(self):
        r = p("2026-12-20 15:00")
        self.assertEqual((r.status, r.utc), ("resolved", "2026-12-20T06:00:00Z"))

    def test_day_month_year_order(self):
        r = p("20 December 2026 15:00 JST")
        self.assertEqual(r.utc, "2026-12-20T06:00:00Z")

    def test_tomorrow_pm(self):
        r = p("tomorrow 3pm")
        self.assertEqual(r.utc, "2026-12-19T06:00:00Z")

    def test_in_days_wall_clock(self):
        r = p("in 3 days")
        self.assertEqual(r.utc, "2026-12-20T18:00:00Z")  # Dec 21 03:00 JST
        self.assertTrue(any("wall-clock" in a for a in r.assumptions))

    def test_in_hours_elapsed(self):
        r = p("in 48 hours")
        self.assertEqual(r.utc, "2026-12-19T18:00:00Z")

    def test_in_zero_days_is_reference(self):
        self.assertEqual(p("in 0 days").utc, "2026-12-17T18:00:00Z")

    def test_business_days_skip_weekend(self):
        # Fri Dec 18 + 3 business days = Mon 21, Tue 22, Wed 23 (03:00 JST)
        r = p("in 3 business days")
        self.assertEqual(r.utc, "2026-12-22T18:00:00Z")
        self.assertTrue(any("no holiday calendar" in a for a in r.assumptions))

    def test_this_friday_today(self):
        self.assertEqual(p("this Friday 3pm").utc, "2026-12-18T06:00:00Z")

    def test_last_friday(self):
        self.assertEqual(p("last Friday 3pm").utc, "2026-12-11T06:00:00Z")

    def test_leap_day_valid(self):
        self.assertEqual(p("Feb 29, 2028 12:00 JST").status, "ambiguous")  # am/pm
        self.assertEqual(p("Feb 29, 2028 15:00 JST").utc, "2028-02-29T06:00:00Z")

    def test_noon_and_midnight(self):
        self.assertEqual(p("Dec 20, 2026 noon JST").utc, "2026-12-20T03:00:00Z")
        r = p("Dec 20, 2026 midnight JST")
        self.assertEqual(r.utc, "2026-12-19T15:00:00Z")
        self.assertTrue(r.warnings)

    def test_24_00_is_next_midnight(self):
        r = p("Dec 20, 2026 24:00 JST")
        self.assertEqual(r.utc, "2026-12-20T15:00:00Z")

    def test_offset_minutes_nepal(self):
        r = p("Dec 20, 2026 15:00 +05:45")
        self.assertEqual(r.utc, "2026-12-20T09:15:00Z")

    def test_iana_zone(self):
        r = p("Dec 20, 2026 15:00 America/New_York")
        self.assertEqual(r.utc, "2026-12-20T20:00:00Z")  # EST = UTC-5

    def test_numeric_date_only_one_reading(self):
        r = p("13/04/2026 15:00 JST")
        self.assertEqual(r.utc, "2026-04-13T06:00:00Z")

    def test_month_addition_clamp_warns(self):
        r = p("in 1 month", reference=datetime.fromisoformat("2026-01-31T03:00:00+09:00"))
        self.assertEqual(r.status, "resolved")
        self.assertTrue(any("MONTH_END_CLAMP" in w for w in r.warnings))
        self.assertEqual(r.utc, "2026-02-27T18:00:00Z")  # Feb 28 03:00 JST

    def test_end_of_month(self):
        r = p("end of month 17:00")
        self.assertEqual(r.utc, "2026-12-31T08:00:00Z")

    def test_by_and_before(self):
        self.assertEqual(p("by Dec 20, 2026 3pm JST").status, "resolved")
        r = p("before Dec 20, 2026 3pm JST")
        self.assertTrue(any("exclusive" in w for w in r.warnings))


class TestAmbiguous(unittest.TestCase):
    def test_date_only_is_interval_not_midnight(self):
        r = p("by Dec 20, 2026")
        self.assertEqual(r.status, "ambiguous")
        self.assertIn("DATE_ONLY", r.reasons)
        self.assertIsNone(r.utc)
        self.assertEqual(r.interval, ["2026-12-19T15:00:00Z", "2026-12-20T15:00:00Z"])

    def test_date_only_policy(self):
        r = p("by Dec 20, 2026", policies={"date_only": "business_close"})
        self.assertEqual((r.status, r.utc), ("resolved", "2026-12-20T08:00:00Z"))
        self.assertTrue(any("date_only" in a for a in r.assumptions))

    def test_ampm_missing(self):
        r = p("Dec 20, 2026 3:00 JST")
        self.assertEqual(r.status, "ambiguous")
        self.assertIn("AMPM_MISSING", r.reasons)
        self.assertEqual([c.utc for c in r.candidates],
                         ["2026-12-19T18:00:00Z", "2026-12-20T06:00:00Z"])

    def test_next_friday_two_candidates(self):
        r = p("next Friday 3pm")
        self.assertEqual(r.status, "ambiguous")
        self.assertIn("NEXT_WEEKDAY_AMBIGUOUS", r.reasons)
        self.assertEqual([c.utc for c in r.candidates],
                         ["2026-12-25T06:00:00Z", "2027-01-01T06:00:00Z"])

    def test_next_friday_policy(self):
        r = p("next Friday 3pm", policies={"next_weekday": "nearest"})
        self.assertEqual(r.utc, "2026-12-25T06:00:00Z")

    def test_eod_undefined_then_policy(self):
        r = p("by EOD Friday")
        self.assertEqual(r.status, "ambiguous")
        self.assertIn("EOD_UNDEFINED", r.reasons)
        r2 = p("by EOD today", policies={"eod": "17:00"})
        self.assertEqual(r2.utc, "2026-12-18T08:00:00Z")

    def test_numeric_date_order(self):
        r = p("03/04/2026 15:00 JST")
        self.assertEqual(r.status, "ambiguous")
        self.assertIn("DATE_ORDER_AMBIGUOUS", r.reasons)
        self.assertEqual(len(r.candidates), 2)
        r2 = p("03/04/2026 15:00 JST", policies={"date_order": "MDY"})
        self.assertEqual(r2.utc, "2026-03-04T06:00:00Z")

    def test_tz_abbrev_cst(self):
        r = p("Dec 20, 2026 15:00 CST")
        self.assertEqual(r.status, "ambiguous")
        self.assertIn("TZ_ABBREV_AMBIGUOUS", r.reasons)
        self.assertEqual(len(r.candidates), 3)

    def test_year_omitted(self):
        r = p("Jan 5 3pm")
        self.assertEqual(r.status, "ambiguous")
        self.assertIn("YEAR_OMITTED", r.reasons)

    def test_vague(self):
        for text in ("ASAP", "sometime soon"):
            r = p(text)
            self.assertEqual((r.status, r.utc), ("ambiguous", None))

    def test_bare_time_date_omitted(self):
        r = p("3pm")
        self.assertEqual(r.status, "ambiguous")
        self.assertIn("DATE_OMITTED", r.reasons)

    def test_dst_fold(self):
        # America/New_York falls back 2026-11-01; 01:30 happens twice.
        r = p("Nov 1, 2026 1:30am America/New_York")
        self.assertEqual(r.status, "ambiguous")
        self.assertIn("DST_FOLD", r.reasons)
        self.assertEqual([c.utc for c in r.candidates],
                         ["2026-11-01T05:30:00Z", "2026-11-01T06:30:00Z"])
        r2 = p("Nov 1, 2026 1:30am America/New_York",
               policies={"dst_fold": "later"})
        self.assertEqual(r2.utc, "2026-11-01T06:30:00Z")

    def test_dst_gap(self):
        # America/New_York springs forward 2026-03-08; 02:30 never happens.
        r = p("Mar 8, 2026 2:30am America/New_York")
        self.assertEqual(r.status, "ambiguous")
        self.assertIn("DST_GAP", r.reasons)
        self.assertEqual(len(r.candidates), 2)

    def test_wall_clock_vs_elapsed_across_dst(self):
        ref = datetime.fromisoformat("2026-03-07T12:00:00-05:00")  # Sat, EST
        days = parse("in 2 days", ref, tz="America/New_York")
        hours = parse("in 48 hours", ref, tz="America/New_York")
        self.assertNotEqual(days.utc, hours.utc)  # DST steals an hour
        self.assertEqual(hours.utc, "2026-03-09T17:00:00Z")
        self.assertEqual(days.utc, "2026-03-09T16:00:00Z")


class TestInvalidUnsupported(unittest.TestCase):
    def test_empty_and_punctuation(self):
        for text in ("", "   ", "!!!", None):
            self.assertEqual(p(text).status, "invalid")

    def test_huge_input_refused_fast(self):
        r = p("Dec 20, 2026 " + "x" * 100_000)
        self.assertEqual((r.status, r.reasons[0]), ("invalid", "INPUT_TOO_LONG"))

    def test_control_characters(self):
        self.assertEqual(p("Dec 20, 2026\x00 3pm").status, "invalid")

    def test_nonexistent_dates(self):
        self.assertEqual(p("Apr 31, 2026 3pm").status, "invalid")
        self.assertEqual(p("Feb 29, 2026 3pm").status, "invalid")

    def test_bad_times(self):
        self.assertEqual(p("Dec 20, 2026 25:00").status, "invalid")
        self.assertEqual(p("Dec 20, 2026 23:60").status, "invalid")
        r = p("Dec 20, 2026 23:59:60")
        self.assertIn("LEAP_SECOND_UNSUPPORTED", r.reasons)

    def test_weekday_mismatch(self):
        # 2026-12-19 is a Saturday, not a Friday.
        r = p("Friday, Dec 19, 2026 3pm")
        self.assertEqual(r.status, "invalid")
        self.assertIn("WEEKDAY_MISMATCH", r.reasons)
        self.assertEqual(p("Saturday, Dec 19, 2026 3pm JST").status, "resolved")

    def test_offset_out_of_range(self):
        self.assertEqual(p("Dec 20, 2026 15:00 +15:00").status, "invalid")

    def test_conflicting_zone_and_offset(self):
        r = p("Dec 20, 2026 15:00 Asia/Tokyo +05:00")
        self.assertEqual(r.status, "invalid")
        self.assertIn("CONFLICTING_TIMEZONE", r.reasons)

    def test_two_digit_year_refused(self):
        r = p("12/20/26 3pm")
        self.assertEqual(r.status, "unsupported")
        self.assertIn("TWO_DIGIT_YEAR", r.reasons)

    def test_recurring_unsupported(self):
        self.assertEqual(p("every Monday 3pm").status, "unsupported")

    def test_unknown_words_not_dropped(self):
        r = p("Dec 20, 2026 3pm banana")
        self.assertEqual(r.status, "unsupported")
        self.assertIn("UNKNOWN_TOKEN", r.reasons)

    def test_huge_relative(self):
        self.assertEqual(p("in 999999999 days").status, "invalid")
        self.assertEqual(p("in -3 days").status, "invalid")

    def test_year_out_of_range(self):
        self.assertEqual(p("Dec 20, 1960 3pm").status, "unsupported")


class TestRobustness(unittest.TestCase):
    def test_fuzz_never_crashes(self):
        rng = random.Random(20261219)
        alphabet = string.printable
        for _ in range(500):
            text = "".join(rng.choice(alphabet) for _ in range(rng.randrange(0, 80)))
            r = p(text)
            self.assertIn(r.status, ("resolved", "ambiguous", "invalid", "unsupported"))

    def test_deterministic(self):
        a, b = p("next Friday 3pm").to_dict(), p("next Friday 3pm").to_dict()
        self.assertEqual(a, b)

    def test_json_schema_keys(self):
        d = p("Dec 20, 2026 3pm JST").to_dict()
        self.assertEqual(set(d), {"status", "input", "reference", "tz", "utc",
                                  "interval", "candidates", "reasons",
                                  "assumptions", "warnings", "trace"})
        json.dumps(d)  # must be serialisable

    def test_fullwidth_normalised(self):
        r = p("Ｄｅｃ ２０, ２０２６ ３ｐｍ ＪＳＴ")
        self.assertEqual(r.utc, "2026-12-20T06:00:00Z")


class TestCli(unittest.TestCase):
    def run_cli(self, *args):
        root = Path(__file__).resolve().parent.parent
        return subprocess.run(
            [sys.executable, "-m", "promise_parser", *args],
            cwd=root, capture_output=True, text=True, timeout=30)

    def test_exit_codes(self):
        ref = ["--reference", "2026-12-18T03:00:00+09:00"]
        self.assertEqual(self.run_cli("Dec 20, 2026 3pm JST", *ref).returncode, 0)
        self.assertEqual(self.run_cli("by EOD Friday", *ref).returncode, 2)
        self.assertEqual(self.run_cli("Apr 31, 2026 3pm", *ref).returncode, 3)
        self.assertEqual(self.run_cli("x", "--reference", "not-a-date").returncode, 64)

    def test_cli_json(self):
        out = self.run_cli("Dec 20, 2026 3pm JST", "--json",
                           "--reference", "2026-12-18T03:00:00+09:00")
        self.assertEqual(json.loads(out.stdout)["utc"], "2026-12-20T06:00:00Z")


if __name__ == "__main__":
    unittest.main()
