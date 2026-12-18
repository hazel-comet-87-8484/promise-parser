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
