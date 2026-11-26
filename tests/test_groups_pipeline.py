"""The full loop on the sample emails with provider=mock (no network, no credentials)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from groups_helpers import (draft_of, fixture_incoming, inbox, make_ctx, run_all)  # noqa: E402

from core.config import ConfigError, load_settings  # noqa: E402
from core.review import WriteBlocked  # noqa: E402
from tools import pipeline, quotes  # noqa: E402
from tools.agent_config import load_agent_config  # noqa: E402


@pytest.fixture()
def ctx(tmp_path):
    settings, cfg, store = make_ctx(tmp_path)
    yield settings, cfg, store
    store.close()


def test_eleven_sample_emails_give_the_expected_outcomes(ctx):
    settings, cfg, store = ctx
    out = run_all(settings, cfg, store)
    status = {k: (r.item.review_status if r.item else r.outcome) for k, r in out.items()}
    assert status == {
        "grp-01": "pending_review", "grp-02": "pending_review", "grp-03": "needs_human",
        "grp-04": "needs_human", "grp-05": "pending_review", "grp-06": "skipped",
        "grp-07": "skipped", "grp-08": "skipped", "grp-09": "needs_human",
        "grp-10": "needs_human", "grp-11": "pending_review"}


def test_group_of_24_is_priced_to_the_cent(ctx):
    settings, cfg, store = ctx
    r = run_all(settings, cfg, store)["grp-01"]
    d = draft_of(r.item)
    assert d["quote_id"] == "Q-GRP-20270302-0001" and d["version"] == 1
    # 12 rooms x 210 x 3 nights = 7,560 rooms; 24 x 24 x 3 + 24 x 72 = 3,456 meals; 12% tax
    assert d["total"] == pytest.approx((7560 + 3456) * 1.12)
    assert "Noted for the kitchen" in d["body"] and "USD 12,337.92" in d["body"]
    assert "[Q-GRP-20270302-0001]" in d["subject"]
    assert "not held until you confirm in writing" in d["body"]
    assert d["language"] == "en" and not d["reasons"]


def test_corporate_sender_gets_the_contracted_rate(ctx):
    settings, cfg, store = ctx
    d = draft_of(run_all(settings, cfg, store)["grp-02"].item)
    assert "6 x USD 179" in d["body"] and "2 x USD 159" in d["body"]
    assert d["total"] == pytest.approx((6 * 179 + 2 * 159) * 5 * 1.12)


def test_sports_team_above_40_rooms_is_quoted_and_sent_to_a_person(ctx):
    settings, cfg, store = ctx
    r = run_all(settings, cfg, store)["grp-03"]
    assert r.item.review_status == "needs_human"
    assert any("block above 40 rooms" in x for x in r.reasons)
    assert any("takes 62% of what is left" in x for x in r.reasons)
    assert draft_of(r.item)["kind"] == "quote"           # the numbers are already worked out


def test_discount_ask_keeps_the_standard_quote_and_asks_a_person(ctx):
    settings, cfg, store = ctx
    r = run_all(settings, cfg, store)["grp-04"]
    assert r.reasons == ["guest asked for a better price"]
    body = draft_of(r.item)["body"]
    assert "15%" not in body                              # no counter offer
    # nights 24 and 25 get the 12% band, night 26 is in the holiday override (no discount)
    assert "USD 210" in body and "USD 239" in body


def test_reply_with_changes_is_a_new_version_of_the_same_quote(ctx):
    settings, cfg, store = ctx
    out = run_all(settings, cfg, store)
    d = draft_of(out["grp-05"].item)
    assert d["quote_id"] == "Q-GRP-20270302-0001" and d["version"] == 2
    assert quotes.get_quote(store, d["quote_id"], 1)["status"] == "replied"
    assert quotes.get_quote(store, d["quote_id"], 2)["peak_rooms"] == 15
    assert "Working lunch" in d["body"] and "Buffet breakfast" in d["body"]     # merged with v1
    assert store.next_sequence("quote", dry_run=True) == 7        # a re-quote burns no number


def test_acceptance_goes_to_a_person_with_no_draft_to_send(ctx):
    settings, cfg, store = ctx
    r = run_all(settings, cfg, store)["grp-09"]
    assert r.reasons == ["group accepted: create the block in the PMS"]
    assert draft_of(r.item)["kind"] == "none" and draft_of(r.item)["body"] == ""
    assert quotes.get_quote(store, "Q-GRP-20270302-0001")["status"] == "accepted"


def test_guest_language_outside_hotel_languages_is_drafted_in_the_default(ctx):
    settings, cfg, store = ctx
    out = run_all(settings, cfg, store)
    fr, es = draft_of(out["grp-10"].item), draft_of(out["grp-11"].item)
    assert fr["language"] == "en" and "guest wrote in fr, not in hotel.languages" in fr["reasons"]
    assert es["language"] == "es" and "**Condiciones**" in es["body"] and not es["reasons"]


def test_prefilter_ignores_auto_mail_without_a_model_call(ctx):
    settings, cfg, store = ctx
    r = run_all(settings, cfg, store)["grp-08"]
    assert r.outcome == "skipped" and r.summary.startswith("auto mail")
    assert not [e for e in store.list_events(r.item.id) if e["action"] == "llm"]
    assert "_gate" not in r.item.payload


def test_gate_rejects_what_is_not_a_group_request(ctx):
    settings, cfg, store = ctx
    r = run_all(settings, cfg, store)["grp-07"]
    assert r.item.review_status == "skipped" and "gate: not a group request" in r.summary


def test_rerun_never_double_processes(ctx):
    settings, cfg, store = ctx
    run_all(settings, cfg, store)
    count = len(store.list_items(limit=500))
    again = run_all(settings, cfg, store)
    assert {r.outcome for r in again.values()} == {"noop"}
    assert len(store.list_items(limit=500)) == count
    assert len(quotes.list_quotes(store)) == 7


def test_nothing_is_sent_in_shadow_mode(ctx, tmp_path):
    settings, cfg, store = ctx
    run_all(settings, cfg, store)
    item = store.list_items(status="pending_review")[0]
    from core.review import approve
    approve(store, item.id)
    from tools import intake
    adapter = intake.mailbox_adapter(settings, cfg.mailboxes[0])
    with pytest.raises(WriteBlocked):
        adapter.send(draft_of(item)["to"], "s", "b", item=store.get_item(item.id))
    assert not (Path(adapter.outbox)).exists()


def test_send_is_refused_in_config_with_one_readable_line(tmp_path):
    def unsafe(s):
        s.agent["autonomy"] = {"reply_email": "send"}
    settings = load_settings(provider="mock", mode="shadow")
    unsafe(settings)
    with pytest.raises(ConfigError) as exc:
        load_agent_config(settings)
    assert "stays a draft" in str(exc.value) and "\n" not in str(exc.value)


def test_amount_check_catches_a_price_the_model_made_up(ctx):
    settings, cfg, store = ctx
    r = run_all(settings, cfg, store)["grp-01"]
    build_amounts = {quotes.round_cents(quotes.money(x)) for x in (210, 12337.92)}
    assert quotes.check_amounts("Rooms from USD 210 each.", build_amounts) == []
    assert quotes.check_amounts("Special price USD 99 per room.", build_amounts) == ["USD 99"]
    assert r.item.draft["reasons"] == []


def test_interactive_stage_resumes_where_it_stopped(tmp_path):
    from core.llm import LLMPendingInteractive
    settings, cfg, store = make_ctx(tmp_path)
    settings.llm.provider = "interactive"
    inc = fixture_incoming(settings, cfg, "grp-01")
    with pytest.raises(LLMPendingInteractive):
        pipeline.process(settings, store, cfg, inc, mode="imap")
    # nothing is claimed or numbered while the gate is pending
    assert store.next_sequence("quote", dry_run=True) == 1
    item = store.get_by_external("email", inc.dedup_key)
    assert item.review_status == "new" and "_gate" not in item.payload
    store.close()
