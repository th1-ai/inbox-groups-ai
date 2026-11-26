#!/usr/bin/env python3
"""tools/run.py - Inbox Groups AI's main loop: intake -> quote -> draft -> queue.

    python3 tools/run.py --once
    python3 tools/run.py --watch
    python3 tools/run.py --once --dry-run
    python3 tools/run.py --once --limit 5 --provider mock

One pass: take group and corporate requests (from the router's handoff folder,
or straight from your mailboxes), skip anything already seen, work out the quote
with rules, ask the model only for the wording, and queue the draft for your
sales team. Nothing is ever sent from here.

--dry-run works on an in-memory copy of the database and writes nothing to the
handoff folder, the quote exports or the attachment folder. The only thing it
still writes is log lines under data/logs/.

Exit codes: 0 ok, 3 waiting on an `interactive` answer, 1 a real error.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.adapters.base import AdapterError  # noqa: E402
from core.config import ConfigError, Settings, load_settings  # noqa: E402
from core.llm import LLMError, LLMPendingInteractive  # noqa: E402
from core.log import Run, get_logger, summary_line  # noqa: E402
from core.store import Store, StoreError  # noqa: E402
from tools import handoff, intake, pipeline, quotes  # noqa: E402
from tools.agent_config import AGENT_CODE, AgentConfig, load_agent_config  # noqa: E402

log = get_logger("run")


def open_store(settings: Settings) -> Store:
    """The real database, or an in-memory copy of it on --dry-run."""
    if not settings.dry_run:
        store = Store(settings)
    else:
        store = Store(settings, path=":memory:")
        real = settings.db_path()
        if real.exists():
            src = sqlite3.connect(f"file:{real}?mode=ro", uri=True)
            src.backup(store.db)
            src.close()
    store.migrate(quotes.SCHEMA)
    return store


def _incoming(settings: Settings, store: Store, cfg: AgentConfig, mode: str, limit: int) -> list:
    if mode == "handoff":
        return [intake.from_handoff(h) for h in handoff.claim_next(AGENT_CODE, limit)]
    pairs = intake.fetch_all(settings, cfg, limit)
    keys = [handoff.dedup_key(m, b.address) for b, m in pairs]
    seen = store.already_processed("email", keys)
    return [intake.from_message(m, b, settings)
            for (b, m), k in zip(pairs, keys) if k not in seen]


def one_pass(settings: Settings, store: Store, cfg: AgentConfig, *, limit: int,
             provider: str | None, mode: str | None = None) -> tuple[int, dict]:
    stats = {"processed": 0, "drafted": 0, "needs_human": 0, "sent": 0, "skipped": 0, "returned": 0}
    handoff.configure(settings)
    mode = mode or handoff.resolve_intake(settings)
    with Run("groups", settings, store) as run:
        run.stats["intake"] = mode
        handoff.write_heartbeat(AGENT_CODE)
        for inc in _incoming(settings, store, cfg, mode, limit):
            try:
                res = pipeline.process(settings, store, cfg, inc, mode=mode, provider=provider)
            except LLMPendingInteractive as exc:
                run.stats.update(stats)
                print(str(exc))
                return 3, stats
            if res.outcome == "noop":
                continue
            if res.outcome in ("skipped", "returned"):
                stats["skipped" if res.outcome == "skipped" else "returned"] += 1
                log.info(res.outcome, reason=res.summary)
                continue
            stats["processed"] += 1
            if res.has_draft:
                stats["drafted"] += 1
            if res.outcome == "needs_human":
                stats["needs_human"] += 1
            log.info("queued", item_id=res.item.id if res.item else "", quote_id=res.quote_id,
                     status=res.item.review_status if res.item else "")
        reaped = store.reap_stuck_sending()
        if reaped:
            log.warn("reaped stuck sends", count=len(reaped))
        removed = handoff.sweep(AGENT_CODE)
        if removed:
            log.info("handoff sweep", removed=removed)
        run.stats.update(stats)
    return 0, stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--once", action="store_true", help="run a single pass (default)")
    group.add_argument("--watch", action="store_true", help="keep running on the poll interval")
    parser.add_argument("--dry-run", action="store_true", help="compute everything, write nothing")
    parser.add_argument("--limit", type=int, default=20, help="max emails per pass")
    parser.add_argument("--provider", default=None, help="override llm.provider for this run")
    parser.add_argument("--poll-seconds", type=int, default=300, help="--watch interval")
    args = parser.parse_args(argv)
    try:
        settings = load_settings(provider=args.provider, dry_run=args.dry_run)
        cfg = load_agent_config(settings)
        store = open_store(settings)
    except (ConfigError, StoreError) as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 1
    try:
        while True:
            code, stats = one_pass(settings, store, cfg, limit=args.limit, provider=args.provider)
            print(summary_line(stats, settings.mode))
            if code != 0 or not args.watch:
                return code
            time.sleep(args.poll_seconds)
    except handoff.HandoffError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except AdapterError as exc:
        print(f"integration error: {exc}", file=sys.stderr)
        print("Run `make doctor` to see what is missing and how to fix it.", file=sys.stderr)
        return 1
    except (LLMError, ConfigError, StoreError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
