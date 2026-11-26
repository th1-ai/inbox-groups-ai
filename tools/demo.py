#!/usr/bin/env python3
"""tools/demo.py - the whole agent on the bundled sample data, zero credentials.

    make demo
    python3 tools/demo.py

Forces `llm.provider=mock` and `mode=shadow`, whatever your config says, and
uses sample files only. Two parts, each with its own database in data/demo/:

  1. Standalone: the agent reads 11 sample emails itself (the same code path as
     a real mailbox), decides which are group requests and quotes them.
  2. Fed by a router: 3 sample handoff files are claimed from a sample handoff
     folder, and the results are written back as done/ and returned/ files.

Nothing is sent: the demo never calls send(). The last line is what the checks read:

    DEMO OK - 9 items processed, 8 drafted, 0 sent (shadow)
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.config import ConfigError, load_settings, repo_root, sub_data_dir  # noqa: E402
from core.log import summary_line  # noqa: E402
from core.store import Store  # noqa: E402
from tools import handoff, intake, pipeline, quotes  # noqa: E402
from tools.agent_config import AGENT_CODE, load_agent_config  # noqa: E402


def _fresh(path: Path) -> Path:
    if path.exists():
        shutil.rmtree(path) if path.is_dir() else path.unlink()
    return path


def _show(inc, res) -> None:
    item = res.item
    if res.outcome in ("skipped", "returned"):
        print(f"  {inc.fixture_id}: \"{inc.subject[:44]}\" -> {res.outcome}: {res.summary}")
        return
    total = ""
    if item is not None and (item.draft or {}).get("kind") == "quote":
        total = f"  {item.draft['quote_id']} v{item.draft['version']}  {item.draft['currency']} {item.draft['total']:,.2f}"
    print(f"  {inc.fixture_id}: \"{inc.subject[:44]}\" -> {item.review_status if item else res.outcome}{total}")
    for reason in res.reasons:
        print(f"      person decides: {reason}")


def main() -> int:
    try:
        settings = load_settings(demo=True)
        cfg = load_agent_config(settings)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 1
    demo_dir = sub_data_dir("demo")
    stats = {"processed": 0, "drafted": 0, "needs_human": 0, "sent": 0}

    # ---- part 1: standalone ----------------------------------------------
    # A folder that does not exist: the demo never touches a real shared handoff folder.
    settings.agent.setdefault("handoff", {})["dir"] = str(demo_dir / "no-handoff-folder")
    store = Store(settings, path=_fresh(demo_dir / "demo.db"))
    store.migrate(quotes.SCHEMA)
    handoff.configure(settings)
    pairs = intake.fetch_all(settings, cfg, 50)
    if not pairs:
        print("no sample emails in fixtures/inbound/ - nothing to demo", file=sys.stderr)
        return 1
    print(f"Inbox Groups AI demo, part 1 of 2: standalone, {len(pairs)} sample emails read like a mailbox\n")
    skipped = 0
    for box, msg in pairs:
        inc = intake.from_message(msg, box, settings)
        res = pipeline.process(settings, store, cfg, inc, mode="imap", provider="mock")
        _show(inc, res)
        if res.outcome in ("skipped", "returned"):
            skipped += 1
            continue
        stats["processed"] += 1
        stats["drafted"] += 1 if res.has_draft else 0
        stats["needs_human"] += 1 if res.outcome == "needs_human" else 0
    print(f"\n{stats['needs_human']} of {stats['processed']} items need a person to decide first; "
          f"{skipped} emails were not group requests.")
    print("Quotes made:")
    for row in quotes.list_quotes(store):
        print(f"  {row['quote_id']} v{row['version']} {row['status']:<8} {row['peak_rooms']} rooms "
              f"{row['arrival']} to {row['departure']}  {row['currency']} {row['total']:,.2f}")
    print(f"Attachable copies: {(demo_dir / 'group-quotes').relative_to(repo_root())}/")
    store.close()

    # ---- part 2: fed by a router -------------------------------------------
    folder = _fresh(demo_dir / "inbox-handoff")
    shutil.copytree(REPO_ROOT / "fixtures" / "handoff" / "inbox-handoff", folder)
    settings.agent.setdefault("handoff", {})["dir"] = str(folder)
    handoff.configure(settings)
    handoff.init_folder()
    store2 = Store(settings, path=_fresh(demo_dir / "demo-handoff.db"))
    store2.migrate(quotes.SCHEMA)
    claimed = handoff.claim_next(AGENT_CODE)
    print(f"\nDemo part 2 of 2: fed by a router, {len(claimed)} handoff files in the sample folder\n")
    for h in claimed:
        inc = intake.from_handoff(h)
        res = pipeline.process(settings, store2, cfg, inc, mode="handoff", provider="mock")
        _show(inc, res)
    base = folder
    print(f"\nHandoff folder after the run: "
          f"{len(list(base.glob('done/groups/*/*.json')))} done, "
          f"{len(list(base.glob('returned/*.json')))} returned, "
          f"{len(list(base.glob('claimed/groups/*.json')))} still claimed.")
    store2.close()

    print("\nNothing was sent: mode is shadow, and the demo never calls send().")
    print("Next: `make review` to see the drafts, or read workflows/10-group-quote.md.\n")
    print(f"DEMO OK — {summary_line(stats, settings.mode)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
