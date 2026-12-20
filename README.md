# Promise Parser

**Code Olympics Winter 2026 — Precision division**

Meeting deadline phrases ("by EOD Friday", "in 3 business days",
"Dec 20, 2026 3pm JST") converted to an exact UTC instant — or, when the
phrase is genuinely ambiguous, refused with named reasons and candidates
instead of a silent guess.

> Status: built during the Code Olympics Winter window
> (2026-12-18 18:00 UTC – 2026-12-21 18:00 UTC). This README only claims
> behaviour that the test suite proves.

## Run it

Python 3.9+ standard library only. No dependencies, nothing to install.

```sh
python3 -m promise_parser "Dec 20, 2026 3pm JST" --reference 2026-12-19T03:00:00+09:00 --tz Asia/Tokyo
python3 -m promise_parser "by EOD Friday" --reference 2026-12-19T03:00:00+09:00 --tz Asia/Tokyo --json
python3 -m promise_parser "来週金曜の午後3時まで" --reference 2026-12-18T03:00:00+09:00
python3 -m promise_parser "in 3 business days" --calendar JP --reference 2026-05-01T03:00:00+09:00
```

Exit codes: `0` resolved, `2` ambiguous, `3` invalid/unsupported,
`64` usage error.

## Run the tests (one command)

```sh
python3 -m unittest discover -s tests -v
```

## Design principles

1. **No silent guessing.** Every result lists the assumptions applied.
   If assumptions cannot make the phrase unique, the result is
   `ambiguous` with candidates — no UTC instant is returned.
2. **The reference time is an input.** The core never reads the clock.
3. **Instants and intervals are different.** A date-only phrase is an
   interval, not midnight in disguise.
4. **Wall-clock and elapsed time are different.** "in 2 days" keeps the
   local wall time; "in 48 hours" is exact elapsed time. Crossing a DST
   change makes these differ, and the result says so.
5. **Failure is a value.** `resolved / ambiguous / invalid / unsupported`
   with machine-readable reason codes. No input crashes the parser.

## AI use disclosure

Planning and design were done by a human with AI assistance before
kickoff. The code and tests in this repository were written during the
competition window with AI assistance, and reviewed against the test
suite. Final submission decisions are the human entrant's.

_Every behaviour claimed below is exercised by the test suite
(84 tests); anything not listed is not claimed._

## Supported phrases (each row is exercised by the test suite)

| Family | Examples | Behaviour |
|---|---|---|
| Absolute | `Dec 20, 2026 3pm JST`, `2026-12-20 15:00`, `20 December 2026 15:00` | Resolved to UTC |
| Deadline modifier | `by ...`, `before ...` (exclusive, warned), `due`, `until` | Modifier recorded in trace |
| Relative calendar | `in 3 days`, `in 2 weeks`, `in 1 month` (month-end clamp warned) | Wall-clock arithmetic |
| Relative elapsed | `in 48 hours`, `in 90 minutes` | Exact elapsed time |
| Business days | `in 3 business days`, `3営業日後` | Skips Sat/Sun; `--calendar JP|US` also skips statutory holidays (2021-2030), `--holiday YYYY-MM-DD` adds caller holidays. No calendar = weekends only, and the assumption is printed either way |
| Japanese | `来週金曜の午後3時まで`, `明日 15時30分`, `2026年12月20日`, `月末 17時`, `3日後`, `48時間後` | 来週/今週/再来週/先週 + weekday is a calendar week (Mon-Sun), so it is unambiguous where English `next Friday` is not |
| Intervals | `今週中`, `来月中`, `今日中` | Returned as a `[start, end)` interval, `INTERVAL_EXPRESSION` — never an instant |
| Weekdays | `this Friday 3pm`, `last Friday 3pm` | Resolved; `next Friday` is ambiguous (see below) |
| Timezones | IANA names, fixed offsets incl. `+05:45`, unique abbreviations (`JST`, `EST`...) | Abbreviations are fixed offsets, no DST rules |
| Special times | `noon`, `midnight` (warned), `24:00` (= next-day 00:00, warned) | Resolved with warnings |

## Ambiguity is a result, not an error

These return `ambiguous` (exit 2) with candidates and reason codes —
never a guessed instant — unless an explicit `--policy` resolves them
(the policy is then recorded in the assumptions):

- Date only (`by Dec 20, 2026`) → interval, `DATE_ONLY`
  (policy: `date_only=start|end|business_close`)
- `3:00` with no am/pm → `AMPM_MISSING` (policy: `ampm=am|pm`)
- `next Friday` → nearest vs following week, `NEXT_WEEKDAY_AMBIGUOUS`
  (policy: `next_weekday=nearest|following_week`)
- `EOD` / `end of week` → `EOD_UNDEFINED` (policy: `eod=17:00`)
- `03/04/2026` → `DATE_ORDER_AMBIGUOUS` (policy: `date_order=MDY|DMY`)
- `CST` / `IST` / `BST` / `AST` → `TZ_ABBREV_AMBIGUOUS`
  (policy: `tz_abbrev=-6` etc., a fixed UTC offset in hours)
- Year omitted (`Jan 5 3pm`) → `YEAR_OMITTED`
  (policy: `year_omitted=this_year|next_year`)
- DST fall-back fold (01:30 twice) → `DST_FOLD`
  (policy: `dst_fold=earlier|later`); spring-forward gap → `DST_GAP`
  (policy: `dst_gap=shift_forward|shift_back`)
- Vague (`ASAP`, `soon`) → `VAGUE_EXPRESSION`; bare time (`3pm`) →
  `DATE_OMITTED`
- Bare weekday (`金曜 午後3時`, `Friday 3pm`) → `WEEKDAY_AMBIGUOUS`;
  `this Friday` / `今週金曜` already past → `THIS_WEEKDAY_PAST`
- Japanese bare hour (`明日 3時`) → `AMPM_MISSING`, same as English

## Rejected, with reasons

Empty/punctuation-only input, >10,000 chars, control characters,
nonexistent dates (`Apr 31`, `Feb 29` in a non-leap year), `25:00`,
`23:60`, leap seconds (`23:59:60`), weekday/date contradictions
(`Friday, Dec 19, 2026` — that date is a Saturday), UTC offsets outside
-12:00..+14:00, IANA zone conflicting with an explicit offset,
two-digit years, years outside 1970-2100, recurring expressions
(`every Monday`), and any unrecognised word (unknown tokens are never
silently dropped).

## Edge cases covered (each is a named test)

Empty/punctuation/emoji-only input; 100k-char input refused by the
10,000-char cap; control characters; Cyrillic homoglyph timezone
abbreviations; unclosed brackets; duplicated/contradictory modifiers
(`next next Friday`, `tomorrow yesterday`); nonexistent dates
(`Apr 31`, non-leap `Feb 29`); `24:00`/`24時` = next-day 00:00 (warned),
`25:00`/`25時` refused; leap seconds; weekday/date contradictions;
offsets `+05:45`, `+08:45`, outside -12:00..+14:00 refused; IANA zone
conflicting with an explicit offset; DST gap and fold in both
hemispheres (New York, Sydney, Auckland), Lord Howe's 30-minute shift,
Chatham UTC+13:45, Apia UTC+13; wall-clock vs elapsed across DST;
month-end clamping (`Jan 31 + 1 month`, `Feb 29 + 1 year`, warned);
year-omitted and two-digit years; business days starting on a weekend,
`0 business days`, JP Golden Week / citizens' holiday, US Thanksgiving
(the Friday after is a business day) and observed Independence Day;
午前12時 = 00:00 vs 午後12時 = 12:00; full-width Japanese; seeded fuzz
(English and Japanese alphabets) never crashes; business-day results
are monotone in n; resolved instants round-trip to the same wall time.

Holiday calendars are computed from the statutory rules (JP: Happy
Monday, equinox formula, substitute and citizens' holidays; US:
5 U.S.C. 6103 with observed-day shifts) and the test suite pins the
full published 2026 lists and the 2027 observed/substitute shifts.
Claimed calendar range is **2021-2030**; outside it, business-day
arithmetic with a calendar returns `unsupported` rather than guessing.

## Explicit non-goals (current)

- Recurring expressions, holiday names ("by Christmas", 「クリスマスまで」),
  free-form prose, era years （令和8年）, late-night notation (`25時`)
- One-off holiday closures (executive-order days off, imperial-event
  holidays) are not in the JP/US calendars — statutory rules only
- Company calendars: pass them with `--holiday` instead
- Leap seconds; years outside 1970-2100; holiday calendars outside
  2021-2030

## Why not an existing date parser?

Most parsers optimise for always returning *a* datetime. For a deadline
someone promised in a meeting, a confident wrong instant is worse than
a refusal: Promise Parser returns the candidates and the exact question
that would resolve them, with a trace of how each token was read.
