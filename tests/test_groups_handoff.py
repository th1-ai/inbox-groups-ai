"""Contract inbox-handoff/1: keys, claims, folders, quotes, and the two intake modes."""

from __future__ import annotations

import json
import os
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from groups_helpers import (copy_handoff_fixture, draft_of, fixture_incoming, make_ctx,  # noqa: E402
                            run_all)

from core.config import repo_root  # noqa: E402
from tools import handoff, intake, pipeline  # noqa: E402
from tools.run import one_pass, open_store  # noqa: E402


def _ctx(tmp_path, with_folder=True, **kw):
    folder = tmp_path / "inbox-handoff"
    settings, cfg, store = make_ctx(tmp_path, handoff_dir=folder, **kw)
    if with_folder:
        shutil.copytree(repo_root() / "fixtures" / "handoff" / "inbox-handoff", folder)
        handoff.init_folder()
    return settings, cfg, store, folder


def _beat(folder, minutes_ago=1):
    at = (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    (folder / "router.heartbeat.json").write_text(json.dumps({"at": at, "pass_id": "p1", "mailboxes": []}))


def test_dedup_key_is_the_contract_formula():
    import hashlib
    key = handoff.dedup_key({"message_id_header": "<A1B2@mail.example.com>"}, "Reservations@Example.com")
    want = hashlib.sha256(b"reservations@example.com\na1b2@mail.example.com").hexdigest()[:16]
    assert key == want
    no_id = handoff.dedup_key({"from_email": "A@Example.com", "subject": "S", "received_at": "t",
                               "body_text": "x" * 600}, "m@example.com")
    assert no_id == hashlib.sha256(("a@example.com\nS\nt\n" + "x" * 500).encode()).hexdigest()[:16]
    assert handoff.thread_key("<A1B2@mail.example.com>") == handoff.thread_key("a1b2@mail.example.com")


def test_auto_picks_handoff_only_while_the_router_is_alive(tmp_path):
    settings, cfg, store, folder = _ctx(tmp_path)
    assert handoff.resolve_intake(settings) == "imap"            # no heartbeat yet
    _beat(folder, 3)
    assert handoff.resolve_intake(settings) == "handoff"
    _beat(folder, 40)                                           # older than router_stale_minutes
    assert handoff.resolve_intake(settings) == "imap"
    (folder / "CONTRACT").write_text("inbox-handoff/2\n")
    _beat(folder, 1)
    assert handoff.resolve_intake(settings) == "imap"


def test_handoff_mode_without_the_folder_says_one_line(tmp_path):
    settings, cfg, store, folder = _ctx(tmp_path, with_folder=False, intake_mode="handoff")
    with pytest.raises(handoff.HandoffError) as exc:
        handoff.resolve_intake(settings)
    assert str(exc.value) == (f"handoff folder {folder} not found: run inbox-router-ai setup "
                              f"or set intake.mode: imap")


def test_claim_is_exclusive_and_standalone_needs_no_folder(tmp_path):
    settings, cfg, store, folder = _ctx(tmp_path)
    assert handoff.claim_email("abc", "inbox-enquiry-ai", "ho_abc_1") is True
    assert handoff.claim_email("abc", "inbox-groups-ai", "ho_abc_1") is False
    assert handoff.claim_email("abc", "inbox-enquiry-ai", "ho_abc_1") is True     # same owner again
    assert handoff.claim_owner("abc") == "inbox-enquiry-ai"
    shutil.rmtree(folder)
    assert handoff.claim_email("zzz", "inbox-groups-ai", "ho_zzz_1") is True      # nothing shared yet


def test_queue_is_claimed_by_rename_and_finished_into_done(tmp_path):
    settings, cfg, store, folder = _ctx(tmp_path)
    got = handoff.claim_next("groups")
    assert len(got) == 3 and not list((folder / "queue" / "groups").glob("*.json"))
    h = got[0]
    assert h.path.parent == folder / "claimed" / "groups" and h.data["status"] == "claimed"
    handoff.finish(h, {"outcome": "drafted", "item_id": "7", "review_status": "pending_review",
                       "summary": "Quoted", "quote_id": "Q-GRP-1"})
    done = list((folder / "done" / "groups").glob("*/*.json"))
    assert len(done) == 1 and not h.path.parent.name == "claimed"
    data = json.loads(done[0].read_text())
    assert data["status"] == "done" and data["result"]["by"] == "inbox-groups-ai"
    assert [x["status"] for x in data["history"]] == ["queued", "claimed", "done"]
    assert not (folder / "claimed" / "groups" / done[0].name).exists()
    assert not list((folder / "tmp").iterdir())                 # atomic: nothing left staged
    assert handoff.refresh_done(data["handoff_id"], "approved", review_status="approved")
    assert json.loads(done[0].read_text())["result"]["review_status"] == "approved"


def test_claim_next_hands_back_work_this_agent_already_holds(tmp_path):
    settings, cfg, store, folder = _ctx(tmp_path)
    first = handoff.claim_next("groups", limit=1)
    again = handoff.claim_next("groups", limit=5)
    assert first[0].handoff_id in {h.handoff_id for h in again} and len(again) == 3


def test_dry_run_writes_nothing_to_the_handoff_folder(tmp_path):
    settings, cfg, store, folder = _ctx(tmp_path)
    before = sorted(str(p.relative_to(folder)) for p in folder.rglob("*"))
    settings.dry_run = True
    assert handoff.write_heartbeat("groups") is None
    assert len(handoff.claim_next("groups")) == 3                # reads, does not rename
    assert handoff.claim_email("k", "inbox-groups-ai", "ho_k_1") is True
    assert handoff.write_quote({"quote_id": "Q-GRP-1"}) is None
    assert sorted(str(p.relative_to(folder)) for p in folder.rglob("*")) == before


def test_foreign_contract_files_are_left_alone(tmp_path):
    settings, cfg, store, folder = _ctx(tmp_path)
    for p in (folder / "queue" / "groups").glob("*.json"):
        data = json.loads(p.read_text())
        data["contract"] = "inbox-handoff/9"
        p.write_text(json.dumps(data))
    assert handoff.claim_next("groups") == []
    assert len(list((folder / "queue" / "groups").glob("*.json"))) == 3


def test_quote_files_round_trip_and_keep_unknown_keys(tmp_path):
    settings, cfg, store, folder = _ctx(tmp_path)
    handoff.write_quote({"quote_id": "Q-GRP-20270302-0001", "agent": "groups", "total": 10.0,
                         "future_key": "kept"})
    assert [q["quote_id"] for q in handoff.read_quotes("open")] == ["Q-GRP-20270302-0001"]
    handoff.update_quote("Q-GRP-20270302-0001", status="replied")
    assert handoff.read_quotes("open") == []
    row = handoff.read_quotes("replied")[0]
    assert row["future_key"] == "kept" and row["contract"] == "inbox-handoff/1" and row["chases"] == []
    assert handoff.update_quote("Q-GRP-NOPE", status="x") is None
    handoff.register_thread("<sent1@mail.example.com>", "groups", 5, "Q-GRP-20270302-0001")
    assert handoff.thread_owner("<other@x>", "<sent1@mail.example.com>")["agent"] == "groups"


# ---- the two pack tests ---------------------------------------------------
def test_pack_handoff_mode_and_imap_mode_make_the_same_item(tmp_path):
    """Same email, either door: same dedup_key, same item, same quote."""
    (tmp_path / "a").mkdir()
    s1, c1, st1, folder = _ctx(tmp_path / "a")
    claimed = {h.dedup_key: h for h in handoff.claim_next("groups")}
    via_handoff = {}
    for h in claimed.values():
        inc = intake.from_handoff(h)
        via_handoff[inc.fixture_id] = (inc, pipeline.process(s1, st1, c1, inc, mode="handoff", provider="mock"))

    (tmp_path / "b").mkdir()
    s2, c2, st2 = make_ctx(tmp_path / "b")
    for fid in ("grp-01", "grp-02"):
        inc_i = fixture_incoming(s2, c2, fid)
        res_i = pipeline.process(s2, st2, c2, inc_i, mode="imap", provider="mock")
        inc_h, res_h = via_handoff[fid]
        assert inc_h.dedup_key == inc_i.dedup_key
        assert res_h.item.external_id == res_i.item.external_id == inc_i.dedup_key
        assert draft_of(res_h.item)["body"] == draft_of(res_i.item)["body"]
        assert draft_of(res_h.item)["quote_id"] and res_h.item.review_status == res_i.item.review_status
    # the router file for a 3 room request goes back, with a reason, and is not an item to review
    assert len(list((folder / "returned").glob("*.json"))) == 1
    ret = json.loads(next((folder / "returned").glob("*.json")).read_text())
    assert ret["status"] == "returned" and ret["result"]["summary"] == "under 5 rooms: enquiry desk"
    assert len(list((folder / "done" / "groups").glob("*/*.json"))) == 2


def test_pack_a_double_feed_cannot_make_two_items(tmp_path):
    settings, cfg, store, folder = _ctx(tmp_path)
    # the same email arrives by handoff first, then the mailbox serves it again
    h = next(x for x in handoff.claim_next("groups") if "grp-01" in x.email["message_id_header"])
    inc_h = intake.from_handoff(h)
    first = pipeline.process(settings, store, cfg, inc_h, mode="handoff", provider="mock")
    second = pipeline.process(settings, store, cfg, fixture_incoming(settings, cfg, "grp-01"),
                              mode="imap", provider="mock")
    assert first.item.id and second.outcome == "noop" and second.item.id == first.item.id


def test_run_pass_in_handoff_mode_writes_a_heartbeat_and_results(tmp_path):
    settings, cfg, store, folder = _ctx(tmp_path)
    _beat(folder)
    code, stats = one_pass(settings, store, cfg, limit=20, provider="mock")
    assert code == 0 and stats["processed"] == 2 and stats["returned"] == 1
    hb = json.loads((folder / "agents" / "groups.heartbeat.json").read_text())
    assert hb["slug"] == "inbox-groups-ai" and hb["mode"] == "shadow"


def test_dry_run_pass_changes_neither_database_nor_folder(tmp_path):
    settings, cfg, store, folder = _ctx(tmp_path)
    store.close()
    settings.dry_run = True
    before = sorted(str(p.relative_to(folder)) for p in folder.rglob("*"))
    for _ in range(2):                                      # twice: no IntegrityError, same result
        mem = open_store(settings)                          # each dry run starts from a copy
        code, stats = one_pass(settings, mem, cfg, limit=20, provider="mock", mode="handoff")
        assert code == 0 and stats["processed"] == 2
        mem.close()
    assert sorted(str(p.relative_to(folder)) for p in folder.rglob("*")) == before
    settings.dry_run = False
    real = open_store(settings)
    assert real.counts() == {} and real.next_sequence("quote", dry_run=True) == 1
    real.close()


def test_dry_run_previews_give_each_quote_its_own_number(tmp_path):
    settings, cfg, store = make_ctx(tmp_path)
    store.close()
    settings.dry_run = True
    mem = open_store(settings)
    out = run_all(settings, cfg, mem)
    ids = [r.quote_id for r in out.values() if r.item and draft_of(r.item).get("kind") == "quote"
           and draft_of(r.item).get("version") == 1]
    assert len(ids) == len(set(ids)) == 6
    mem.close()
    settings.dry_run = False
    real = open_store(settings)
    assert real.next_sequence("quote", dry_run=True) == 1      # the real counter never moved
    real.close()


def test_router_size_rule_rate_question_is_quoted_and_other_intents_go_back(tmp_path):
    """The router sends 5+ room rate questions here with intent rate_availability (pack test)."""
    settings, cfg, store, folder = _ctx(tmp_path)
    held = {x.dedup_key: x for x in handoff.claim_next("groups")}
    h = next(x for x in held.values() if "grp-01" in x.email["message_id_header"])
    h.route["intent"] = "rate_availability"
    res = pipeline.process(settings, store, cfg, intake.from_handoff(h), mode="handoff", provider="mock")
    assert res.outcome != "returned" and draft_of(res.item)["quote_id"]
    other = next(x for x in held.values() if x.dedup_key != h.dedup_key)
    other.route["intent"] = "cancellation"
    res2 = pipeline.process(settings, store, cfg, intake.from_handoff(other), mode="handoff", provider="mock")
    assert res2.outcome == "returned" and "not a group request" in res2.summary
