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

_Details — supported phrases, edge cases covered, and explicit
non-goals — are added as each behaviour lands with its tests._

## Supported phrases (each row is exercised by the test suite)

| Family | Examples | Behaviour |
|---|---|---|
| Absolute | `Dec 20, 2026 3pm JST`, `2026-12-20 15:00`, `20 December 2026 15:00` | Resolved to UTC |
| Deadline modifier | `by ...`, `before ...` (exclusive, warned), `due`, `until` | Modifier recorded in trace |
| Relative calendar | `in 3 days`, `in 2 weeks`, `in 1 month` (month-end clamp warned) | Wall-clock arithmetic |
| Relative elapsed | `in 48 hours`, `in 90 minutes` | Exact elapsed time |
| Business days | `in 3 business days` | Skips Sat/Sun; **no holiday calendar yet** (assumption printed) |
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

## Rejected, with reasons

Empty/punctuation-only input, >10,000 chars, control characters,
nonexistent dates (`Apr 31`, `Feb 29` in a non-leap year), `25:00`,
`23:60`, leap seconds (`23:59:60`), weekday/date contradictions
(`Friday, Dec 19, 2026` — that date is a Saturday), UTC offsets outside
-12:00..+14:00, IANA zone conflicting with an explicit offset,
two-digit years, years outside 1970-2100, recurring expressions
(`every Monday`), and any unrecognised word (unknown tokens are never
silently dropped).

## Explicit non-goals (current)

- Japanese phrases (planned; not claimed until tested)
- Holiday calendars for business days (weekends only, assumption printed)
- Recurring expressions, holiday names ("by Christmas"), free-form prose
- Leap seconds; years outside 1970-2100

## Why not an existing date parser?

Most parsers optimise for always returning *a* datetime. For a deadline
someone promised in a meeting, a confident wrong instant is worse than
a refusal: Promise Parser returns the candidates and the exact question
that would resolve them, with a trace of how each token was read.
