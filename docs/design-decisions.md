# Design decisions (walkthrough)

Two modules do the work: `promise_parser/core.py` (parsing and
resolution) and `promise_parser/holidays.py` (JP/US statutory holiday
rules); `cli.py` only formats results and maps status to exit codes.

1. **Normalisation** — NFKC (full-width input works), 10,000-char cap,
   control characters rejected. Linear scans only; no backtracking regexes
   over unbounded input.
2. **Extraction** — deadline modifier, timezone (IANA / offset /
   abbreviation), end-of-day marker, time of day, then the date phrase.
   Whatever words remain unrecognised make the result `unsupported`
   (`UNKNOWN_TOKEN`) instead of being dropped.
3. **Resolution** — calendar arithmetic via `datetime`/`zoneinfo`.
   DST folds/gaps are detected by round-tripping both `fold` values
   through UTC and checking the wall time survives.
4. **Ambiguity policy** — strict by default. `--policy key=value`
   resolves one named ambiguity and is recorded in `assumptions`, so a
   resolved result always shows what was decided for it.
5. **Reference time is an input** — the core never reads the clock;
   the CLI defaults it to now and prints the value used.

Why stdlib only: judges run the tests from a clean checkout; zero
dependencies means the one test command cannot fail on installation.
Why `unittest`: same reason — it ships with Python.

6. **Holiday calendars are rules, not tables** — JP substitute/citizens'
   holidays and US observed-day shifts fall out of the statutory rules;
   the tests pin the full published 2026 lists so a rule error cannot
   hide. Claimed range 2021-2030; outside it the parser refuses rather
   than extrapolating law it has not verified.
7. **Japanese week words differ from English** — 来週金曜 names a
   calendar week, so it resolves; English `next Friday` does not, so it
   is ambiguous. The parser follows each language's actual semantics
   instead of forcing one model on both.
