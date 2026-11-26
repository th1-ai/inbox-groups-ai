#!/usr/bin/env python3
"""tools/review.py - work the review queue: list / show / approve / edit / reject / send.

    python3 tools/review.py list [--status needs_human]
    python3 tools/review.py show <id>
    python3 tools/review.py approve <id> [--note "..."]
    python3 tools/review.py edit <id> --body-file draft.txt [--subject "..."] [--note "..."]
    python3 tools/review.py reject <id> --reason "wrong rate"
    python3 tools/review.py retry <id>        # re-queue a failed send
    python3 tools/review.py send              # send everything approved or edited (live mode only)
    python3 tools/review.py stale             # go-live step: retire the shadow-era queue
    python3 tools/review.py quotes            # every group quote and its status

Only this tool writes `approved` / `edited` / `rejected`. In shadow mode an
approval is recorded and the quote file for the follow-up agent is written with
`"shadow": true`; nothing is sent. Guest sends stay drafts that a person approves.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.config import ConfigError, load_settings  # noqa: E402
from core.review import (WriteBlocked, approve, edit, list_queue, reject, retry, show,  # noqa: E402
                         stale_backlog)
from core.store import Store, StoreError  # noqa: E402
from tools import handoff, intake, quotes  # noqa: E402
from tools.agent_config import AGENT_CODE, Mailbox, load_agent_config  # noqa: E402
from tools.run import open_store  # noqa: E402


def _line(item) -> str:
    draft = item.draft or {}
    email = (item.payload or {}).get("email", {})
    sample = "[SAMPLE] " if item.is_sample else ""
    return (f"  {item.id[:8]}  {item.review_status:<14} {draft.get('quote_id', '-'):<22} "
            f"{sample}{email.get('subject', '')[:48]}")


def _find(store: Store, ref: str):
    item = store.get_item(ref)
    if item is None:
        matches = [i for i in store.list_items(limit=500) if i.id.startswith(ref)]
        item = matches[0] if len(matches) == 1 else None
    if item is None:
        raise StoreError(f"no item {ref}. Run `python3 tools/review.py list` to see the ids.")
    return item


def _sync_done(item, review_status: str, note: str, outcome: str | None = None, **extra) -> None:
    hid = (item.payload or {}).get("handoff_id", "")
    if hid:
        handoff.refresh_done(hid, note, review_status=review_status, outcome=outcome,
                             summary=extra.get("summary"), quote_id=extra.get("quote_id"))


def cmd_list(store, args) -> int:
    items = list_queue(store, status=args.status, limit=args.limit)
    if not items:
        print("Nothing is waiting for you.")
        return 0
    print(f"{len(items)} item(s) waiting:\n")
    for item in items:
        print(_line(item))
    print("\nRun `python3 tools/review.py show <id>` for the full draft and the reasons.")
    return 0


def cmd_show(store, args) -> int:
    item = _find(store, args.id)
    detail = show(store, item.id)
    draft = item.draft or {}
    if draft.get("reasons"):
        print("A person must decide because:")
        for r in draft["reasons"]:
            print(f"  - {r}")
        print()
    print(json.dumps(detail, indent=2, ensure_ascii=False, default=str))
    return 0


def _check_sendable(item) -> None:
    draft = item.draft or {}
    if not (draft.get("body") or "").strip():
        raise StoreError("this item has no draft to approve. Write the reply to a file and run "
                         "`python3 tools/review.py edit <id> --body-file <file>`.")


def _after_approval(settings, store, item) -> None:
    if settings.mode != "live":
        quotes.publish(settings, store, item)
    _sync_done(item, item.review_status, f"{item.review_status} by a person", outcome="drafted")


def cmd_approve(settings, store, args) -> int:
    item = _find(store, args.id)
    _check_sendable(item)
    item = approve(store, item.id, note=args.note or "")
    _after_approval(settings, store, item)
    print(f"approved {item.id[:8]} - " + ("recorded, nothing is sent in shadow mode"
                                          if settings.mode != "live" else "now in the send queue"))
    return 0


def cmd_edit(settings, store, args) -> int:
    item = _find(store, args.id)
    body = Path(args.body_file).read_text(encoding="utf-8")
    new_draft = dict(item.draft or {})
    new_draft["body"] = body
    if args.subject:
        new_draft["subject"] = args.subject
    if not body.strip():
        raise StoreError("the body file is empty")
    item = edit(store, item.id, new_draft, note=args.note or "")
    _after_approval(settings, store, item)
    print(f"edited {item.id[:8]} - " + ("recorded, nothing is sent in shadow mode"
                                        if settings.mode != "live" else "now in the send queue"))
    return 0


def cmd_reject(store, args) -> int:
    item = _find(store, args.id)
    item = reject(store, item.id, reason=args.reason or "")
    _sync_done(item, "rejected", f"rejected: {args.reason or 'no reason given'}", outcome="skipped",
               summary=f"draft rejected by the team: {args.reason or 'no reason given'}")
    print(f"rejected {item.id[:8]}")
    return 0


def cmd_retry(store, args) -> int:
    item = retry(store, _find(store, args.id).id)
    print(f"queued {item.id[:8]} for another send attempt")
    return 0


def _adapter_for(settings, cfg, item):
    address = ((item.payload or {}).get("mailbox") or {}).get("address", "")
    box = next((b for b in cfg.mailboxes if b.address.lower() == address.lower()),
               Mailbox("", address, ""))
    return intake.mailbox_adapter(settings, box)


def cmd_send(settings, store, cfg, args) -> int:
    claimed = store.claim_for_send(limit=args.limit)
    if not claimed:
        print("Nothing approved or edited is waiting to send.")
        return 0
    sent = failed = 0
    for item in claimed:
        draft = item.draft or {}
        try:
            email = _adapter_for(settings, cfg, item)
            result = email.send(draft.get("to"), draft.get("subject", ""), draft.get("body", ""),
                                reply_to_message_id=draft.get("reply_to_message_id") or None, item=item)
        except WriteBlocked as exc:
            store.transition(item.id, "approved", "agent", {"blocked": str(exc)[:200]})
            print(f"blocked {item.id[:8]} (approval kept): {exc}")
            failed += 1
            continue
        except Exception as exc:  # noqa: BLE001 - record and go on, never crash the batch
            store.mark_send_failed(item.id, str(exc))
            print(f"failed {item.id[:8]}: {exc}")
            failed += 1
            continue
        message_id = result.get("message_id")
        done = store.mark_sent(item.id, message_id)
        quotes.publish(settings, store, done, sent_message_id=str(message_id or ""))
        _sync_done(done, "sent", "sent after approval", outcome="sent")
        print(f"sent {item.id[:8]}")
        sent += 1
    print(f"\n{sent} sent, {failed} not sent.")
    return 0 if failed == 0 else 1


def cmd_quotes(store) -> int:
    rows = quotes.list_quotes(store)
    if not rows:
        print("No group quotes yet.")
        return 0
    for r in rows:
        print(f"  {r['quote_id']} v{r['version']}  {r['status']:<9} {r['company'] or r['guest_email']:<28} "
              f"{r['arrival']} to {r['departure']}  {r['peak_rooms']} rooms  {r['currency']} {r['total']:,.2f}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("list", help="what is waiting for a person")
    p.add_argument("--status", default=None)
    p.add_argument("--limit", type=int, default=50)
    sub.add_parser("show", help="full detail for one item").add_argument("id")
    p = sub.add_parser("approve", help="approve the draft unchanged")
    p.add_argument("id")
    p.add_argument("--note", default="")
    p = sub.add_parser("edit", help="rewrite the draft, then queue it")
    p.add_argument("id")
    p.add_argument("--body-file", required=True)
    p.add_argument("--subject", default=None)
    p.add_argument("--note", default="")
    p = sub.add_parser("reject", help="discard the draft")
    p.add_argument("id")
    p.add_argument("--reason", "--note", dest="reason", default="")
    sub.add_parser("retry", help="re-queue a failed send").add_argument("id")
    p = sub.add_parser("send", help="send everything approved or edited (live mode)")
    p.add_argument("--limit", type=int, default=20)
    sub.add_parser("stale", help="go-live step: mark every un-sent draft stale")
    sub.add_parser("quotes", help="list every group quote and its status")
    args = parser.parse_args(argv)
    try:
        settings = load_settings()
        cfg = load_agent_config(settings)
        handoff.configure(settings)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 1
    store = open_store(settings)
    try:
        c = args.command
        if c == "list":
            return cmd_list(store, args)
        if c == "show":
            return cmd_show(store, args)
        if c == "approve":
            return cmd_approve(settings, store, args)
        if c == "edit":
            return cmd_edit(settings, store, args)
        if c == "reject":
            return cmd_reject(store, args)
        if c == "retry":
            return cmd_retry(store, args)
        if c == "send":
            return cmd_send(settings, store, cfg, args)
        if c == "quotes":
            return cmd_quotes(store)
        moved = stale_backlog(store)
        print(f"marked {len(moved)} item(s) stale. Nothing from before go-live will be sent.")
        return 0
    except (StoreError, KeyError) as exc:
        print(f"cannot do that: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"cannot read the file: {exc}", file=sys.stderr)
        return 1
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
