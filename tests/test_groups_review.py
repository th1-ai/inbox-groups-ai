"""Approval, rejection and sending: the shadow guard, quote files, done-file rewrites, CSV rates."""

from __future__ import annotations

import json
import shutil
import sys
from argparse import Namespace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from groups_helpers import draft_of, make_ctx, run_all  # noqa: E402

from core.config import repo_root  # noqa: E402
from core.store import StoreError  # noqa: E402
from tools import handoff, intake, pipeline, review  # noqa: E402


def _folder_ctx(tmp_path):
    folder = tmp_path / "inbox-handoff"
    settings, cfg, store = make_ctx(tmp_path, handoff_dir=folder)
    shutil.copytree(repo_root() / "fixtures" / "handoff" / "inbox-handoff", folder)
    handoff.init_folder()
    return settings, cfg, store, folder


def _handoff_pass(settings, cfg, store):
    for h in handoff.claim_next("groups"):
        inc = intake.from_handoff(h)
        pipeline.process(settings, store, cfg, inc, mode="handoff", provider="mock")


def _item_for(store, quote_id):
    return next(i for i in store.list_items(limit=100) if draft_of(i).get("quote_id") == quote_id
                and draft_of(i).get("version") == 1)


def test_approval_in_shadow_is_recorded_and_writes_a_shadow_quote_file(tmp_path):
    settings, cfg, store, folder = _folder_ctx(tmp_path)
    _handoff_pass(settings, cfg, store)
    item = store.list_items(status="pending_review")[0]
    review.cmd_approve(settings, store, Namespace(id=item.id, note=""))
    assert store.get_item(item.id).review_status == "approved"
    quote = json.loads((folder / "quotes" / f"{draft_of(item)['quote_id']}.json").read_text())
    assert quote["shadow"] is True and quote["status"] == "open" and quote["agent"] == "groups"
    assert quote["quote_id"] == draft_of(item)["quote_id"] and quote["currency"] == "USD"
    assert quote["subject"].endswith(f"[{quote['quote_id']}]") and quote["sent_message_id"] == ""
    done = json.loads(next((folder / "done" / "groups").glob(f"*/{item.payload['handoff_id']}.json")).read_text())
    assert done["result"]["review_status"] == "approved" and done["result"]["outcome"] == "drafted"
    # the send is blocked by the shadow guard and the approval stands
    assert review.cmd_send(settings, store, cfg, Namespace(limit=5)) == 1
    assert store.get_item(item.id).review_status == "approved"


def test_reject_rewrites_the_done_file_and_keeps_a_lesson(tmp_path):
    settings, cfg, store, folder = _folder_ctx(tmp_path)
    _handoff_pass(settings, cfg, store)
    item = store.list_items(status="pending_review")[0]
    review.cmd_reject(store, Namespace(id=item.id, reason="wrong rate"))
    assert store.get_item(item.id).review_status == "rejected"
    results = [json.loads(p.read_text())["result"] for p in (folder / "done" / "groups").glob("*/*.json")]
    assert any(r["review_status"] == "rejected" and "wrong rate" in r["summary"] for r in results)
    assert store.list_learnings()


def test_an_item_with_no_quote_cannot_be_approved_blind(tmp_path):
    settings, cfg, store = make_ctx(tmp_path)
    out = run_all(settings, cfg, store)
    with pytest.raises(StoreError) as exc:
        review.cmd_approve(settings, store, Namespace(id=out["grp-09"].item.id, note=""))
    assert "no draft to approve" in str(exc.value)


def test_edit_replaces_the_body_and_queues_it(tmp_path):
    settings, cfg, store = make_ctx(tmp_path)
    out = run_all(settings, cfg, store)
    body = tmp_path / "body.txt"
    body.write_text("Dear Tom,\n\nOur sales team will call you today.\n", encoding="utf-8")
    review.cmd_edit(settings, store, Namespace(id=out["grp-03"].item.id, body_file=str(body),
                                               subject=None, note="large block"))
    item = store.get_item(out["grp-03"].item.id)
    assert item.review_status == "edited" and "will call you today" in draft_of(item)["body"]
    assert store.list_learnings()[0]["lesson"] == "large block"


def test_live_send_writes_the_quote_file_and_registers_the_thread(tmp_path):
    settings, cfg, store, folder = _folder_ctx(tmp_path)
    settings.mode = "live"
    _handoff_pass(settings, cfg, store)
    item = store.list_items(status="pending_review")[0]
    review.cmd_approve(settings, store, Namespace(id=item.id, note=""))
    assert not list((folder / "quotes").glob("*.json"))          # live: written after the send
    assert review.cmd_send(settings, store, cfg, Namespace(limit=5)) == 0
    sent = store.get_item(item.id)
    assert sent.review_status == "sent" and sent.sent_message_id
    quote = json.loads((folder / "quotes" / f"{draft_of(item)['quote_id']}.json").read_text())
    assert quote["shadow"] is False and quote["sent_message_id"] == sent.sent_message_id
    thread = handoff.thread_owner(sent.sent_message_id)
    assert thread["agent"] == "groups" and thread["quote_id"] == quote["quote_id"]
    done = json.loads(next((folder / "done" / "groups").glob(f"*/{item.payload['handoff_id']}.json")).read_text())
    assert done["result"]["outcome"] == "sent"


def test_a_reply_in_a_thread_we_sent_is_matched_without_the_gate(tmp_path):
    settings, cfg, store, folder = _folder_ctx(tmp_path)
    handoff.register_thread("<sent9@mail.example.com>", "groups", 1, "Q-GRP-20270302-0001")
    from groups_helpers import fixture_incoming
    inc = fixture_incoming(settings, cfg, "grp-05")
    inc.in_reply_to = "<sent9@mail.example.com>"
    inc.subject = "Re: your quote"                      # the quote id is gone from the subject
    inc.body_text = "We accept the quote."
    assert intake.quote_id_in(inc) == ""
    assert intake.thread_match(inc)["quote_id"] == "Q-GRP-20270302-0001"


def test_quote_reads_rates_from_pms_csv_exports(tmp_path):
    def use_csv(s):
        s.systems.pms.adapter = "csv"
    settings, cfg, store = make_ctx(tmp_path, mutate=use_csv)
    imports = repo_root() / "data" / "imports"
    imports.mkdir(parents=True, exist_ok=True)
    (imports / "rooms.csv").write_text("id,name,count\ndouble,Double,50\ntwin,Twin,40\n", encoding="utf-8")
    rows = ["date,room_type_id,price,available"]
    for d in ("2027-05-13", "2027-05-14", "2027-05-15"):
        rows += [f"{d},double,300,40", f"{d},twin,300,32"]
    (imports / "rates.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    out = run_all(settings, cfg, store)
    body = draft_of(out["grp-01"].item)["body"]
    assert "USD 264" in body                                   # 300 x 0.88 from the CSV, not the fixtures


def test_report_counts_come_from_the_database(tmp_path):
    from tools.report import build
    settings, cfg, store = make_ctx(tmp_path)
    run_all(settings, cfg, store)
    r = build(store, 30)
    assert r["emails_seen"] == 11 and r["not_group_requests"] == 3 and r["quotes_drafted"] == 7
