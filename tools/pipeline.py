"""tools/pipeline.py - one email, start to finish: intake, extract, quote, draft, queue.

    intake (prefilter, gate, claim)  ->  extract (LLM)  ->  size + contract + availability
    + rates + meals + terms (rules)  ->  reply prose (LLM)  ->  quote table (code)  ->  queue

Each LLM stage is cached on the item (`_gate`, `_extract`, `_reply`), so a run that
stops on an `interactive` prompt resumes at the stage that is still missing.
The quote number is taken only after the last LLM stage has answered.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from core.adapters import get_pms
from core.config import Settings
from core.llm import LLMSchemaError, complete
from core.store import Item, Store
from core.templates import build_prompt
from tools import handoff, intake, quotes
from tools.agent_config import AGENT_CODE, AGENT_SLUG, AgentConfig
from tools.group_engine import (DIETARY_RE, DISCOUNT_RE, Meal, Night, Params, QuoteBuild, Request,
                                money)
from tools.knowledge import (load_contracts, load_fnb, load_pricing, load_terms)
from tools.group_engine import build_quote

SCHEMAS = Path(__file__).resolve().parent.parent / "prompts" / "schemas"
GROUP_INTENTS = ("group_booking", "corporate_rate", "quote_reply", "thread_reply")
# The router sends a rate question for 5+ rooms or 10+ guests to the group desk and keeps
# its intent (router rule "5+ rooms: group desk"). The quote engine's own room count
# decides; under `groups.min_rooms` it goes back with "under 5 rooms: enquiry desk".
SIZE_ROUTED_INTENTS = ("rate_availability", "new_booking_request")
MEETING_RE = re.compile(r"(meeting (room|space)|conference|boardroom|seminar room|ballroom)", re.I)
ACCEPT_REASON = "group accepted: create the block in the PMS"


def _schema(name: str) -> dict:
    return json.loads((SCHEMAS / f"{name}.json").read_text(encoding="utf-8"))


@dataclass
class Result:
    outcome: str                    # drafted | needs_human | skipped | returned | noop
    item: Item | None = None
    summary: str = ""
    quote_id: str = ""
    reasons: list[str] = field(default_factory=list)

    @property
    def has_draft(self) -> bool:
        """True when a priced quote draft was queued."""
        return bool(self.item and (self.item.draft or {}).get("kind") == "quote")


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------
def _cache(store: Store, item: Item, key: str, value: Any) -> Item:
    payload = {**(item.payload or {}), key: value}
    return store.set_fields(item.id, payload=payload) or item


def _skip(store: Store, item: Item, reason: str) -> Item:
    item = _cache(store, item, "_skip_reason", reason)
    store.record_event(item.id, "agent", "skipped", {"reason": reason})
    return store.transition(item.id, "skipped", actor="agent", detail={"reason": reason})


def _quote_date(inc: intake.Incoming) -> str:
    text = (inc.received_at or "")[:10]
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return date.today().isoformat()


def _body_for_prompt(inc: intake.Incoming) -> dict:
    return {"from": inc.from_email, "from_name": inc.from_name, "subject": inc.subject,
            "body": inc.body_text[:6000], "received_at": inc.received_at}


def _llm(task: str, settings: Settings, store: Store, item: Item, inc: intake.Incoming,
         schema: str, payload: Any, provider: str | None, **vars: Any) -> dict:
    prompt = build_prompt(task, settings=settings, item=payload, fixture_id=inc.fixture_id, **vars)
    result = complete(task, prompt, _schema(schema), settings=settings, provider=provider,
                      store=store, item_id=item.id, fixture_id=inc.fixture_id,
                      effort=settings.llm.effort, max_tokens=settings.llm.max_tokens)
    return result.data or {}


def _finish_handoff(inc: intake.Incoming, res: Result, status: str) -> None:
    if inc.handoff is None:
        return
    handoff.finish(inc.handoff, {
        "outcome": res.outcome if res.outcome in ("drafted", "needs_human", "skipped", "failed") else "skipped",
        "item_id": res.item.id if res.item else "", "review_status": status,
        "summary": res.summary, "quote_id": res.quote_id})


# --------------------------------------------------------------------------
# inventory from the PMS (read only)
# --------------------------------------------------------------------------
def load_inventory(settings: Settings, arrival: str, departure: str) -> tuple[list[Night], dict]:
    from datetime import timedelta
    pms = get_pms(settings)
    last = (date.fromisoformat(departure) - timedelta(days=1)).isoformat()
    rows = pms.get_rates(arrival, max(arrival, last))
    names = {rt.id: rt.name for rt in pms.list_room_types()}
    nights = [Night(r.date, r.room_type_id, money(r.price), int(r.available), bool(r.closed)) for r in rows]
    return nights, names


# --------------------------------------------------------------------------
# request <-> extract
# --------------------------------------------------------------------------
REQUEST_KEYS = ("arrival", "departure", "rooms", "rooms_by_night", "room_nights", "room_mix", "guests",
                "meals", "company", "group_type")


def request_dict(extract: dict) -> dict:
    return {k: extract.get(k) for k in REQUEST_KEYS}


def merge_request(prev: dict, new: dict) -> dict:
    """The earlier request with what the reply CHANGES laid over it."""
    out = dict(prev)
    for key in REQUEST_KEYS:
        value = new.get(key)
        if value in (None, [], "", 0):
            continue
        if key == "meals":
            kept = {m["meal"]: m for m in out.get("meals") or []}
            kept.update({m["meal"]: m for m in value})
            out["meals"] = list(kept.values())
        elif key == "rooms":
            out["rooms"], out["rooms_by_night"], out["room_nights"] = value, [], None
        else:
            out[key] = value
    return out


def to_request(req: dict, inc: intake.Incoming, quote_date: str) -> Request:
    sentences = [s.strip() for s in re.split(r"[.!?\n]+", inc.body_text) if DIETARY_RE.search(s)]
    return Request(
        arrival=req.get("arrival") or "", departure=req.get("departure") or "",
        rooms=int(req.get("rooms") or 0),
        rooms_by_night={r["date"]: int(r["rooms"]) for r in req.get("rooms_by_night") or []},
        room_nights=int(req.get("room_nights") or 0),
        room_mix={m["room_type"]: int(m["rooms"]) for m in req.get("room_mix") or []},
        guests=int(req.get("guests") or 0),
        meals=[Meal(m["meal"], int(m.get("days") or 1), int(m.get("guests") or 0)) for m in req.get("meals") or []],
        company=req.get("company") or "", sender_email=inc.from_email, dietary=sentences[:4],
        asks_discount=bool(DISCOUNT_RE.search(inc.body_text)), quote_date=quote_date)


def engine_params(cfg: AgentConfig) -> Params:
    g = cfg.groups
    return Params(g.min_rooms, g.max_auto_rooms, g.max_share_of_available, g.release_days,
                  g.attrition_pct, g.option_days, g.guests_per_room_default, g.default_room_type)


# --------------------------------------------------------------------------
# the flow
# --------------------------------------------------------------------------
def process(settings: Settings, store: Store, cfg: AgentConfig, inc: intake.Incoming, *,
            mode: str, provider: str | None = None) -> Result:
    """Handle one email. Idempotent: the same email never makes a second item."""
    existing = store.get_by_external("email", inc.dedup_key)
    if existing is not None and existing.review_status != "new":
        if inc.handoff is not None and inc.handoff.data.get("status") == "claimed":
            _finish_handoff(inc, Result("drafted" if existing.review_status != "skipped" else "skipped",
                                        existing, "already handled"), existing.review_status)
        return Result("noop", existing, "already handled")
    item = store.upsert_item("email", inc.dedup_key, kind="email", payload=inc.payload())

    # ---- 1. intake -------------------------------------------------------
    reasons: list[str] = []
    qid = intake.quote_id_in(inc)
    tmatch = intake.thread_match(inc)
    if tmatch and tmatch.get("agent") == AGENT_CODE and not qid:
        qid = str(tmatch.get("quote_id") or "")
    intent = inc.route.get("intent", "") if mode == "handoff" else ""
    if mode == "imap":
        why = intake.prefilter(inc, intake.own_addresses(settings, cfg), cfg.ota_domains)
        if why:
            item = _skip(store, item, why)
            return Result("skipped", item, why)
        if qid:
            intent = "quote_reply"
        else:
            gate = (item.payload or {}).get("_gate")
            if gate is None:
                gate = _llm("gate", settings, store, item, inc, "gate", _body_for_prompt(inc), provider)
                item = _cache(store, item, "_gate", gate)
            if not gate.get("is_mine") or float(gate.get("confidence", 0)) < cfg.gate_confidence:
                why = (f"gate: not a group request ({gate.get('intent')}, "
                       f"{float(gate.get('confidence', 0)):.2f})")
                item = _skip(store, item, why)
                return Result("skipped", item, why, reasons=list(gate.get("reasons") or []))
            intent = gate.get("intent", "group_booking")
            if gate.get("needs_person"):
                reasons += [f"gate: {r}" for r in gate.get("reasons") or []] or ["gate asked for a person"]
        owner = handoff.claim_owner(inc.dedup_key)
        if not handoff.claim_email(inc.dedup_key, AGENT_SLUG, handoff.handoff_id_for(inc.dedup_key)):
            why = f"claimed by {owner}"
            item = _skip(store, item, why)
            return Result("skipped", item, why)
    else:
        if intent not in GROUP_INTENTS and intent not in SIZE_ROUTED_INTENTS:
            why = f"intent {intent or 'unknown'} is not a group request"
            item = _skip(store, item, why)
            res = Result("returned", item, why)
            if inc.handoff is not None:
                handoff.return_to_router(inc.handoff, why)
            return res
        if inc.route.get("needs_person"):
            reasons += [f"router: {r}" for r in inc.route.get("reasons") or []] or ["router asked for a person"]

    # ---- 2. extract (LLM) --------------------------------------------------
    prev = quotes.get_quote(store, qid) if qid else None
    extract = (item.payload or {}).get("_extract")
    if extract is None:
        note = (f"This is a reply to quote {qid}. Return only what the sender CHANGES. Leave out "
                f"(null or empty) everything that stays as in the quote." if prev else "")
        room_types = ", ".join(sorted(_room_type_ids(settings))) or "single, double, twin"
        try:
            extract = _llm("extract", settings, store, item, inc, "extract", _body_for_prompt(inc), provider,
                           previous_note=note, room_types=room_types, today=_quote_date(inc))
        except LLMSchemaError as exc:
            return _no_draft(store, item, inc, "needs_human", [f"extract failed: {exc}"], error=str(exc))
        item = _cache(store, item, "_extract", extract)
    lang = (extract.get("language") or inc.language or settings.hotel.default_language).lower()
    langs = settings.hotel.languages
    draft_lang = lang if lang in langs else settings.hotel.default_language
    if lang not in langs:
        reasons.append(f"guest wrote in {lang}, not in hotel.languages")
    if float(extract.get("confidence", 0)) < cfg.groups.extract_confidence:
        reasons.append(f"extract confidence {float(extract.get('confidence', 0)):.2f} is under "
                       f"{cfg.groups.extract_confidence:.2f}")

    # ---- 3. replies to a quote --------------------------------------------
    kind = extract.get("reply_kind", "new_request")
    if qid and prev is None:
        return _no_draft(store, item, inc, "needs_human",
                         reasons + [f"reply mentions quote {qid}, which this agent did not create"])
    if prev is not None and kind in ("accept", "decline", "question", "other"):
        return _quote_answer(settings, store, item, inc, prev, kind, reasons)
    base = merge_request(prev["request"], request_dict(extract)) if prev is not None else request_dict(extract)
    version = (int(prev["version"]) + 1) if prev is not None else 1

    # ---- 4. the quote, by rules -------------------------------------------
    qdate = _quote_date(inc)
    req = to_request(base, inc, qdate)
    if not req.arrival or not req.departure:
        build = QuoteBuild(action="incomplete", action_reason="arrival and departure dates are missing")
    else:
        inventory, names = load_inventory(settings, req.arrival, req.departure)
        terms, _ = load_terms()
        build = build_quote(req, engine_params(cfg), load_pricing(), load_fnb(), terms, load_contracts(),
                            inventory, settings.hotel.currency, names)
    if build.action == "return_to_router":
        item = _skip(store, item, build.action_reason)
        res = Result("returned", item, build.action_reason)
        if inc.handoff is not None:
            handoff.return_to_router(inc.handoff, build.action_reason)
        return res
    if build.action == "incomplete":
        return _no_draft(store, item, inc, "needs_human", reasons + [build.action_reason])
    reasons += [f.text for f in build.flags]
    if inc.attachments:
        build.notes.append("Attachments received (" + ", ".join(a.get("filename", "") for a in inc.attachments)
                           + "): a person reads them.")
    meeting = bool(MEETING_RE.search(inc.body_text))

    # ---- 5. reply prose (LLM) ---------------------------------------------
    prose = (item.payload or {}).get("_reply")
    if prose is None:
        summary = _quote_summary(build, req, settings, meeting)
        try:
            prose = _llm("reply", settings, store, item, inc, "reply",
                         {"email": _body_for_prompt(inc), "quote": summary, "version": version,
                          "meeting_space": meeting}, provider, draft_language=draft_lang)
        except LLMSchemaError as exc:
            return _no_draft(store, item, inc, "needs_human", reasons + [f"reply failed: {exc}"], error=str(exc))
        item = _cache(store, item, "_reply", prose)

    # ---- 6. number, table, draft ------------------------------------------
    quote_id = qid if prev is not None else (item.payload or {}).get("_quote_id")
    if not quote_id:
        # A dry run works on an in-memory copy, so its counter may move; a real store never does.
        in_memory = store.path.name == ":memory:"
        quote_id = quotes.new_quote_id(store, qdate, settings.dry_run and not in_memory)
        item = _cache(store, item, "_quote_id", quote_id)
    bad = quotes.check_amounts(" ".join([prose["greeting"], prose["included"], prose["next_steps"]]), build.amounts)
    if bad:
        reasons.append("draft mentions an amount that is not in the quote: " + ", ".join(bad))
    if prose.get("needs_human"):
        reasons.append("the draft asks for a person to check it")
    if meeting:
        build.notes.append("Meeting space: events desk (not priced here).")
    notes = list(prose.get("notes") or []) + list(build.notes if meeting else [])
    body = quotes.compose_body(prose, build, settings.hotel.currency, draft_lang)
    draft = {"kind": "quote", "subject": quotes.subject_for(quote_id, req.arrival, req.departure, draft_lang),
             "body": body, "to": inc.from_email, "reply_to_message_id": inc.message_id_header,
             "quote_id": quote_id, "version": version, "language": draft_lang,
             "reasons": reasons, "notes": notes, "total": float(build.total),
             "currency": settings.hotel.currency, "needs_human": bool(reasons)}
    quotes.save_quote(store, quote_id=quote_id, version=version, item_id=item.id, build=build,
                      request=base, guest_email=inc.from_email, guest_name=inc.from_name,
                      language=draft_lang, company=req.company, arrival=req.arrival,
                      departure=req.departure, currency=settings.hotel.currency)
    if prev is not None:
        quotes.set_status(store, quote_id, int(prev["version"]), "replied")
    if not settings.dry_run:
        quotes.export_markdown(quote_id, version, build, settings.hotel.currency, draft_lang,
                               f"For {inc.from_name or inc.from_email}, {req.arrival} to {req.departure}.",
                               demo=settings.demo)
    for line in build.explain:
        store.record_event(item.id, "agent", "priced", {"line": line})
    item = store.set_fields(item.id, intent=intent, confidence=float(extract.get("confidence", 0)),
                            draft=draft) or item
    status = "needs_human" if reasons else "pending_review"
    item = store.transition(item.id, status, actor="agent", detail={"quote_id": quote_id, "reasons": reasons})
    summary = f"{'Re-quoted' if prev is not None else 'Quoted'} {build.peak_rooms} rooms, {req.arrival} to {req.departure}"
    res = Result("needs_human" if reasons else "drafted", item, summary, quote_id, reasons)
    _finish_handoff(inc, res, status)
    return res


# --------------------------------------------------------------------------
# pieces
# --------------------------------------------------------------------------
def _room_type_ids(settings: Settings) -> list[str]:
    try:
        return [rt.id for rt in get_pms(settings).list_room_types()]
    except Exception:  # noqa: BLE001 - only used to word a prompt
        return []


def _quote_summary(build: QuoteBuild, req: Request, settings: Settings, meeting: bool) -> dict:
    return {"arrival": req.arrival, "departure": req.departure, "nights": len(build.nights),
            "rooms": build.peak_rooms, "guests": build.guests,
            "meals": [x.label for x in build.lines if x.kind == "fnb"],
            "left_out": [n for n in build.notes if "left out" in n or "not on the menu" in n],
            "kitchen_notes": [n for n in build.notes if n.startswith("Noted for the kitchen")],
            "option_date": build.terms.get("option_date"), "release_date": build.terms.get("release_date"),
            "asks_discount": req.asks_discount, "contract_rate_used": bool(build.contract_id),
            "not_quoted": build.unavailable, "currency": settings.hotel.currency}


def _no_draft(store: Store, item: Item, inc: intake.Incoming, outcome: str, reasons: list[str],
              error: str | None = None) -> Result:
    """needs_human with no quote: a person writes the reply (nothing to approve blind)."""
    draft = {"kind": "none", "subject": f"Re: {inc.subject}", "body": "", "to": inc.from_email,
             "reply_to_message_id": inc.message_id_header, "reasons": reasons, "needs_human": True}
    if error:
        store.set_fields(item.id, error=error[:500])
    store.set_fields(item.id, draft=draft)
    item = store.transition(item.id, "needs_human", actor="agent", detail={"reasons": reasons})
    res = Result("needs_human", item, "; ".join(reasons), reasons=reasons)
    _finish_handoff(inc, res, "needs_human")
    return res


def _quote_answer(settings: Settings, store: Store, item: Item, inc: intake.Incoming, prev: dict,
                  kind: str, reasons: list[str]) -> Result:
    qid, version = prev["quote_id"], int(prev["version"])
    if kind == "accept":
        quotes.set_status(store, qid, version, "accepted")
        handoff.update_quote(qid, status="replied")
        reasons = reasons + [ACCEPT_REASON]
    elif kind == "decline":
        quotes.set_status(store, qid, version, "declined")
        handoff.update_quote(qid, status="declined")
        reasons = reasons + ["group declined the quote"]
    else:
        quotes.set_status(store, qid, version, "replied")
        handoff.update_quote(qid, status="replied")
        reasons = reasons + ["the reply is a question: a person answers"]
    res = _no_draft(store, item, inc, "needs_human", reasons)
    res.quote_id = qid
    return res
