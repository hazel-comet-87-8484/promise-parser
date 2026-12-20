"""Command-line interface.  Exit codes: 0 resolved, 2 ambiguous,
3 invalid/unsupported, 64 usage error."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .core import parse

EXIT = {"resolved": 0, "ambiguous": 2, "invalid": 3, "unsupported": 3}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="promise-parser",
        description="Convert a deadline phrase to an exact UTC instant, "
                    "or refuse with named ambiguity reasons.")
    parser.add_argument("phrase", help='e.g. "by EOD Friday"')
    parser.add_argument("--reference",
                        help="ISO 8601 reference instant (default: now; "
                             "the value used is always printed)")
    parser.add_argument("--tz", default="Asia/Tokyo",
                        help="speaker IANA timezone (default Asia/Tokyo)")
    parser.add_argument("--policy", action="append", default=[],
                        metavar="KEY=VALUE",
                        help="resolve a named ambiguity, e.g. --policy eod=17:00 "
                             "--policy date_order=MDY --policy next_weekday=nearest")
    parser.add_argument("--calendar", choices=["JP", "US", "none"],
                        help="holiday calendar for business days "
                             "(default: none, weekends only)")
    parser.add_argument("--holiday", action="append", default=[],
                        metavar="YYYY-MM-DD",
                        help="extra non-business day (repeatable)")
    parser.add_argument("--json", action="store_true", help="emit JSON")
    args = parser.parse_args(argv)

    try:
        zone = ZoneInfo(args.tz)
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        print(f"error: unknown timezone {args.tz!r}", file=sys.stderr)
        return 64
    if args.reference:
        try:
            reference = datetime.fromisoformat(
                args.reference.replace("Z", "+00:00"))
        except ValueError:
            print(f"error: --reference is not ISO 8601: {args.reference!r}",
                  file=sys.stderr)
            return 64
        if reference.tzinfo is None:
            print("error: --reference must carry a UTC offset", file=sys.stderr)
            return 64
    else:
        reference = datetime.now(timezone.utc)
    policies = {}
    for item in args.policy:
        if "=" not in item:
            print(f"error: --policy needs KEY=VALUE, got {item!r}", file=sys.stderr)
            return 64
        key, value = item.split("=", 1)
        policies[key.strip()] = value.strip()

    result = parse(args.phrase, reference, tz=args.tz, policies=policies,
                   calendar=args.calendar, holidays=args.holiday)
    if args.json:
        print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
    else:
        print(f"input:     {result.text!r}")
        print(f"reference: {result.reference}  (speaker tz {result.tz})")
        print(f"status:    {result.status}")
        if result.utc:
            local = datetime.fromisoformat(
                result.utc.replace("Z", "+00:00")).astimezone(zone)
            print(f"utc:       {result.utc}")
            print(f"local:     {local.isoformat()} ({args.tz})")
        if result.interval:
            print(f"interval:  [{result.interval[0]}, {result.interval[1]})")
        for cand in result.candidates:
            shown = cand.utc or (f"[{cand.interval[0]}, {cand.interval[1]})"
                                 if cand.interval else "")
            print(f"candidate: {cand.label} -> {shown}")
        for reason in result.reasons:
            print(f"reason:    {reason}")
        for assumption in result.assumptions:
            print(f"assumed:   {assumption}")
        for warning in result.warnings:
            print(f"warning:   {warning}")
        for step in result.trace:
            print(f"trace:     {step}")
    return EXIT[result.status]


if __name__ == "__main__":
    raise SystemExit(main())
