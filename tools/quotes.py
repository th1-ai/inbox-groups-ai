"""tools/quotes.py - store, render and publish group quotes.

The quote table and the terms are printed by this module from the engine's
numbers. The model only writes the greeting and two short paragraphs around
them (`prompts/reply.md`), and `check_amounts` rejects any price it invents.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from core.config import Settings, repo_root, sub_data_dir
from core.store import Store
from tools import handoff
from tools.agent_config import AGENT_CODE, QUOTE_CODE
from tools.group_engine import QuoteBuild, day_label, fmt_money, money, round_cents

SCHEMA = """
CREATE TABLE IF NOT EXISTS group_quotes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  quote_id TEXT NOT NULL,
  version INTEGER NOT NULL DEFAULT 1,
  item_id TEXT,
  company TEXT, contract_id TEXT,
  guest_email TEXT, guest_name TEXT, language TEXT,
  arrival TEXT, departure TEXT, peak_rooms INTEGER, guests INTEGER,
  rooms_total REAL, fnb_total REAL, taxes REAL, total REAL, currency TEXT,
  option_date TEXT, release_date TEXT,
  status TEXT NOT NULL DEFAULT 'draft',
  request_json TEXT,
  created_at TEXT, updated_at TEXT,
  UNIQUE (quote_id, version)
);
CREATE TABLE IF NOT EXISTS group_quote_lines (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  quote_id TEXT NOT NULL, version INTEGER NOT NULL,
  kind TEXT, date TEXT, label TEXT, qty REAL, unit_price REAL, amount REAL, explain TEXT
);
CREATE INDEX IF NOT EXISTS idx_group_quote_lines ON group_quote_lines (quote_id, version);
"""

STATUSES = ("draft", "approved", "sent", "replied", "accepted", "declined", "expired")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_quote_id(store: Store, quote_date: str, dry_run: bool) -> str:
    """Q-GRP-<YYYYMMDD>-<NNNN>. The counter never moves on --dry-run."""
    n = store.next_sequence("quote", dry_run=dry_run)
    return f"Q-{QUOTE_CODE}-{quote_date.replace('-', '')}-{n:04d}"


def save_quote(store: Store, *, quote_id: str, version: int, item_id: str, build: QuoteBuild,
               request: dict, guest_email: str, guest_name: str, language: str, company: str,
               arrival: str, departure: str, currency: str) -> None:
    now = _now()
    t = build.terms
    store.db.execute(
        "INSERT OR REPLACE INTO group_quotes (quote_id, version, item_id, company, contract_id, "
        "guest_email, guest_name, language, arrival, departure, peak_rooms, guests, rooms_total, "
        "fnb_total, taxes, total, currency, option_date, release_date, status, request_json, "
        "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (quote_id, version, item_id, company, build.contract_id, guest_email, guest_name, language,
         arrival, departure, build.peak_rooms, build.guests, float(build.rooms_total),
         float(build.fnb_total), float(build.taxes), float(build.total), currency,
         t.get("option_date", ""), t.get("release_date", ""), "draft",
         json.dumps(request, ensure_ascii=False), now, now))
    store.db.execute("DELETE FROM group_quote_lines WHERE quote_id=? AND version=?", (quote_id, version))
    for line in build.lines:
        store.db.execute(
            "INSERT INTO group_quote_lines (quote_id, version, kind, date, label, qty, unit_price, "
            "amount, explain) VALUES (?,?,?,?,?,?,?,?,?)",
            (quote_id, version, line.kind, line.date, line.label, line.qty, line.unit_price,
             line.amount, line.explain))


def get_quote(store: Store, quote_id: str, version: int | None = None) -> dict | None:
    if version is None:
        row = store.db.execute("SELECT * FROM group_quotes WHERE quote_id=? ORDER BY version DESC LIMIT 1",
                               (quote_id,)).fetchone()
    else:
        row = store.db.execute("SELECT * FROM group_quotes WHERE quote_id=? AND version=?",
                               (quote_id, version)).fetchone()
    if row is None:
        return None
    out = dict(row)
    out["request"] = json.loads(out.pop("request_json") or "{}")
    return out


def set_status(store: Store, quote_id: str, version: int, status: str) -> None:
    if status not in STATUSES:
        raise ValueError(f"unknown quote status '{status}'")
    store.db.execute("UPDATE group_quotes SET status=?, updated_at=? WHERE quote_id=? AND version=?",
                     (status, _now(), quote_id, version))


def list_quotes(store: Store) -> list[dict]:
    return [dict(r) for r in store.db.execute(
        "SELECT quote_id, version, status, company, guest_email, arrival, departure, peak_rooms, "
        "total, currency FROM group_quotes ORDER BY id").fetchall()]


# --------------------------------------------------------------------------
# rendering
# --------------------------------------------------------------------------
LABELS = {
    "en": {"subject": "Your group quote for {a} to {d}", "rooms": "Rooms", "meals": "Meals",
           "total": "Total", "not_quoted": "Not quoted", "terms": "Terms",
           "deposit": "Deposit: {pct:g}% of the total ({amount}), due {days} days after you confirm in writing.",
           "release": "Release date: {date}. Until then the group can reduce the block by up to {drop} room(s) ({pct:g}%) at no charge.",
           "option": "This quote is open until {date}.",
           "held": "The rooms are not held until you confirm in writing.",
           "notes": "Notes", "night": "night", "x": "x"},
    "es": {"subject": "Su cotización de grupo del {a} al {d}", "rooms": "Habitaciones", "meals": "Comidas",
           "total": "Total", "not_quoted": "Sin cotizar", "terms": "Condiciones",
           "deposit": "Depósito: {pct:g}% del total ({amount}), a pagar {days} días después de confirmar por escrito.",
           "release": "Fecha de liberación: {date}. Hasta entonces el grupo puede reducir el bloque hasta {drop} habitación(es) ({pct:g}%) sin cargo.",
           "option": "Esta cotización está abierta hasta el {date}.",
           "held": "Las habitaciones no quedan reservadas hasta que confirme por escrito.",
           "notes": "Notas", "night": "noche", "x": "x"},
}


def labels(lang: str) -> dict:
    return LABELS.get(lang, LABELS["en"])


def subject_for(quote_id: str, arrival: str, departure: str, lang: str) -> str:
    return labels(lang)["subject"].format(a=day_label(arrival), d=day_label(departure)) + f" [{quote_id}]"


def line_text(line: Any, currency: str, lang: str) -> str:
    lab = labels(lang)
    if line.kind == "room":
        return (f"{line.label}, {day_label(line.date)}: {line.qty:g} {lab['x']} {fmt_money(line.unit_price, currency)} = "
                f"{fmt_money(line.amount, currency)}")
    if line.kind == "fnb":
        return (f"{line.label}: {line.qty:g} {lab['x']} {fmt_money(line.unit_price, currency)} = "
                f"{fmt_money(line.amount, currency)}")
    return f"{line.label}: {fmt_money(line.amount, currency)}"


def quote_block(build: QuoteBuild, currency: str, lang: str) -> str:
    """The fixed part of the email: lines, total, terms. No model involved."""
    lab, t = labels(lang), build.terms
    parts: list[str] = []
    rooms = [x for x in build.lines if x.kind == "room"]
    meals = [x for x in build.lines if x.kind == "fnb"]
    tax = [x for x in build.lines if x.kind == "tax"]
    if rooms:
        parts.append(f"**{lab['rooms']}**\n" + "\n".join("- " + line_text(x, currency, lang) for x in rooms))
    if meals:
        parts.append(f"**{lab['meals']}**\n" + "\n".join("- " + line_text(x, currency, lang) for x in meals))
    tail = [line_text(x, currency, lang) for x in tax]
    tail.append(f"**{lab['total']}: {fmt_money(build.total, currency)}**")
    parts.append("\n".join(tail))
    if build.unavailable:
        parts.append(f"**{lab['not_quoted']}**\n" + "\n".join("- " + u for u in build.unavailable))
    terms = [lab["deposit"].format(pct=t["deposit_pct"], amount=fmt_money(t["deposit_amount"], currency),
                                   days=t["deposit_due_days"]),
             lab["release"].format(date=t["release_date"], drop=t["rooms_can_drop"], pct=t["attrition_pct"]),
             lab["option"].format(date=t["option_date"]), lab["held"]]
    parts.append(f"**{lab['terms']}**\n" + "\n".join("- " + x for x in terms))
    if build.notes:
        parts.append(f"**{lab['notes']}**\n" + "\n".join("- " + n for n in build.notes))
    return "\n\n".join(parts)


def compose_body(prose: dict, build: QuoteBuild, currency: str, lang: str) -> str:
    return "\n\n".join([prose["greeting"].strip(), prose["included"].strip(),
                        quote_block(build, currency, lang), prose["next_steps"].strip()])


def export_markdown(quote_id: str, version: int, build: QuoteBuild, currency: str, lang: str,
                    header: str, demo: bool = False) -> str:
    """data/exports/group-quotes/<quote_id>.md - the attachable copy, with a real table."""
    rows = ["| Item | Date | Qty | Unit | Amount |", "|---|---|---|---|---|"]
    for x in build.lines:
        rows.append(f"| {x.label} | {x.date} | {x.qty:g} | {fmt_money(x.unit_price, currency)} | "
                    f"{fmt_money(x.amount, currency)} |")
    rows.append(f"| **Total** | | | | **{fmt_money(build.total, currency)}** |")
    text = (f"# Group quote {quote_id} (version {version})\n\n{header}\n\n" + "\n".join(rows)
            + "\n\n" + quote_block(build, currency, lang) + "\n")
    path = (sub_data_dir("demo") if demo else sub_data_dir("exports")) / "group-quotes"
    path.mkdir(parents=True, exist_ok=True)
    (path / f"{quote_id}.md").write_text(text, encoding="utf-8")
    return str(path / f"{quote_id}.md")


# --------------------------------------------------------------------------
# the post-draft amount check
# --------------------------------------------------------------------------
_AMOUNT = re.compile(r"(?:[$€£]\s?\d[\d,]*(?:\.\d+)?|\b\d[\d,]*(?:\.\d+)?\s?(?:USD|EUR|GBP|CAD|AUD|CHF)\b|"
                     r"\b(?:USD|EUR|GBP|CAD|AUD|CHF)\s?\d[\d,]*(?:\.\d+)?)", re.I)


def check_amounts(text: str, allowed: set[Decimal]) -> list[str]:
    """Money amounts in `text` that are not in the quote. Empty list = clean."""
    bad = []
    for m in _AMOUNT.finditer(text or ""):
        digits = re.search(r"\d[\d,]*(?:\.\d+)?", m.group(0))
        try:
            value = round_cents(Decimal(digits.group(0).replace(",", "")))
        except (InvalidOperation, AttributeError):
            continue
        if value not in allowed:
            bad.append(m.group(0).strip())
    return bad


# --------------------------------------------------------------------------
# approval -> the handoff quote file and thread
# --------------------------------------------------------------------------
def publish(settings: Settings, store: Store, item: Any, *, sent_message_id: str = "") -> str | None:
    """Write or update quotes/<quote_id>.json after approval (shadow) or after a send (live).

    Shadow: written at approval with shadow=true and sent_at = the approval time.
    Live: written after the send, with the real Message-ID, and the thread is registered.
    """
    draft = item.draft or {}
    quote_id, version = draft.get("quote_id"), int(draft.get("version") or 1)
    if not quote_id or draft.get("kind") != "quote":
        return None
    row = get_quote(store, quote_id, version)
    if row is None:
        return None
    now = _now()
    email = (item.payload or {}).get("email", {})
    box = (item.payload or {}).get("mailbox", {})
    live = settings.mode == "live" and bool(sent_message_id)
    fields = {
        "agent": AGENT_CODE, "status": "open", "shadow": not live,
        "guest_email": row["guest_email"], "guest_name": row["guest_name"],
        "language": row["language"], "mailbox_address": box.get("address", ""),
        "thread_id": email.get("thread_id") or email.get("message_id_header", ""),
        "sent_message_id": sent_message_id if live else "",
        "subject": draft.get("subject", ""), "sent_at": now,
        "valid_until": f"{row['option_date']}T23:59:59Z", "check_in": row["arrival"],
        "check_out": row["departure"], "total": float(round_cents(money(row["total"]))),
        "currency": row["currency"],
        "summary": f"{row['peak_rooms']} rooms, {row['guests']} guests, {row['arrival']} to {row['departure']}",
    }
    existing = [q for q in handoff.read_quotes(None) if q.get("quote_id") == quote_id]
    if existing:
        handoff.update_quote(quote_id, **fields)
    else:
        handoff.write_quote({"quote_id": quote_id, **fields})
    set_status(store, quote_id, version, "sent" if live else "approved")
    if live:
        handoff.register_thread(sent_message_id, AGENT_CODE, item.id, quote_id)
    return quote_id
