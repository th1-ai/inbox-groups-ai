#!/usr/bin/env python3
"""tools/report.py - what Inbox Groups AI did, and what it cost.

    make report
    python3 tools/report.py [--days 30]

Reads data/agent.db only. Shows request volume, how many quotes were drafted,
how many needed a person, how many drafts your team edited before approving
(the edit rate), the time from the email arriving to the draft being ready, and
model usage. The numbers are counts and times from your own database; the
report does not estimate revenue.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.config import ConfigError, load_settings  # noqa: E402
from core.store import Store  # noqa: E402
from tools import quotes  # noqa: E402


def _parse(text: str | None):
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None


def build(store: Store, days: int) -> dict:
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    rows = [dict(r) for r in store.db.execute(
        "SELECT * FROM items WHERE kind='email' AND created_at >= ?", (since,)).fetchall()]
    by = {}
    for r in rows:
        by[r["review_status"]] = by.get(r["review_status"], 0) + 1
    quoted = [r for r in rows if r["draft_json"] and '"kind": "quote"' in r["draft_json"].replace('":"', '": "')]
    edited = by.get("edited", 0)
    decided = edited + by.get("approved", 0) + by.get("sent", 0)
    minutes = []
    for r in quoted:
        created, updated = _parse(r["created_at"]), _parse(r["updated_at"])
        if created and updated:
            minutes.append((updated - created).total_seconds() / 60)
    usage = store.usage_totals(since)
    return {
        "days": days, "emails_seen": len(rows), "group_requests": len(rows) - by.get("skipped", 0),
        "not_group_requests": by.get("skipped", 0), "quotes_drafted": len(quoted),
        "needs_a_person": by.get("needs_human", 0), "approved_or_sent": decided,
        "edited_before_approval": edited,
        "edit_rate_pct": round(100 * edited / decided) if decided else None,
        "median_minutes_to_draft": round(sorted(minutes)[len(minutes) // 2], 1) if minutes else None,
        "quotes_by_status": {q["status"]: sum(1 for x in quotes.list_quotes(store) if x["status"] == q["status"])
                             for q in quotes.list_quotes(store)},
        "usage": usage,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--days", type=int, default=30)
    args = parser.parse_args(argv)
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 1
    store = Store(settings)
    store.migrate(quotes.SCHEMA)
    try:
        r = build(store, args.days)
    finally:
        pass
    print(f"Inbox Groups AI - last {r['days']} days ({settings.mode} mode)\n")
    print(f"  Emails seen:                {r['emails_seen']}")
    print(f"  Group or corporate requests: {r['group_requests']}  (others skipped: {r['not_group_requests']})")
    print(f"  Quotes drafted:             {r['quotes_drafted']}")
    print(f"  Waiting on a person:        {r['needs_a_person']}")
    print(f"  Approved or sent:           {r['approved_or_sent']}")
    rate = r["edit_rate_pct"]
    print(f"  Edited before approval:     {r['edited_before_approval']}" + (f"  ({rate}%)" if rate is not None else ""))
    mins = r["median_minutes_to_draft"]
    print(f"  Median email to draft:      {mins} min" if mins is not None else "  Median email to draft:      n/a")
    print(f"  Quotes by status:           {r['quotes_by_status'] or 'none yet'}")
    u = r["usage"] or {}
    print(f"  Model usage:                {u}")
    store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
