"""tools/intake.py - how an email reaches the agent, in either mode.

`Incoming` is one email in a single shape, whether it came from your mailbox
(imap mode) or from a router's handoff file (handoff mode). The same email gets
the same `dedup_key` either way, so a double feed can never create two items.

Also here: the shared prefilter (handoff contract section 12.8) and the mailbox
adapters (one per `mailboxes:` entry).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.adapters import get_email
from core.adapters.base import EmailMessage, save_attachments
from core.adapters.email_imap import ImapEmail
from core.config import Settings, repo_root
from tools import handoff
from tools.agent_config import AgentConfig, Mailbox

AUTO_SUBJECT_RE = re.compile(
    r"^\s*(re:\s*)?(auto(matic)?[ -]?reply|out of office|undeliverable|"
    r"delivery status notification|mail delivery failed)", re.I)
QUOTE_ID_RE = re.compile(r"Q-GRP-\d{8}-\d{4}")
HEADER_KEYS = ("Message-ID", "In-Reply-To", "References", "Auto-Submitted", "List-Id",
               "List-Unsubscribe", "Precedence", "X-Autoreply", "X-Autorespond")


@dataclass
class Incoming:
    dedup_key: str
    mailbox_name: str
    mailbox_address: str
    message_id_header: str
    thread_id: str
    in_reply_to: str
    references: str
    from_email: str
    from_name: str
    to: list[str]
    cc: list[str]
    subject: str
    received_at: str
    language: str
    body_text: str
    headers: dict = field(default_factory=dict)
    attachments: list[dict] = field(default_factory=list)
    handoff: Any = None            # a handoff.Handoff in handoff mode
    route: dict = field(default_factory=dict)

    @property
    def fixture_id(self) -> str:
        """Local part of the Message-ID: names the mock answers in fixtures/expected/."""
        mid = self.message_id_header.strip().strip("<>")
        return re.sub(r"[^A-Za-z0-9_-]+", "-", mid.split("@")[0]) or self.dedup_key

    @property
    def handoff_id(self) -> str:
        return self.handoff.handoff_id if self.handoff is not None else ""

    def payload(self) -> dict:
        """What is stored on the item. Headers live at email.extra.headers (spec 12.8)."""
        return {
            "mailbox": {"name": self.mailbox_name, "address": self.mailbox_address},
            "email": {
                "message_id_header": self.message_id_header, "thread_id": self.thread_id,
                "in_reply_to": self.in_reply_to, "references": self.references,
                "from_email": self.from_email, "from_name": self.from_name, "to": self.to,
                "cc": self.cc, "subject": self.subject, "received_at": self.received_at,
                "language": self.language, "body_text": self.body_text,
                "attachments": self.attachments, "extra": {"headers": self.headers},
            },
            "route": self.route, "handoff_id": self.handoff_id,
        }


def _headers_of(msg: EmailMessage) -> dict:
    raw = (msg.extra or {}).get("headers")
    out = {k: "" for k in HEADER_KEYS}
    if isinstance(raw, dict):
        out.update({k: str(v or "") for k, v in raw.items()})
    if msg.in_reply_to and not out.get("In-Reply-To"):
        out["In-Reply-To"] = msg.in_reply_to
    if msg.references and not out.get("References"):
        out["References"] = msg.references
    if msg.message_id_header and not out.get("Message-ID"):
        out["Message-ID"] = msg.message_id_header
    return out


def _attachment_rows(msg: EmailMessage, key: str, settings: Settings) -> list[dict]:
    """Attachment metadata rows. Bytes are saved only on a real run (never on --dry-run)."""
    if msg.attachments:
        if not settings.dry_run:
            dest = repo_root() / "data" / "attachments" / key
            save_attachments(msg.attachments, dest, relative_to=repo_root())
        return [a.to_dict() for a in msg.attachments]
    raw = (msg.extra or {}).get("attachments")   # the mock mailbox keeps fixture rows here
    return [dict(r) for r in raw if isinstance(r, dict)] if isinstance(raw, list) else []


def from_message(msg: EmailMessage, box: Mailbox, settings: Settings) -> Incoming:
    from core.i18n import detect_language
    key = handoff.dedup_key(msg, box.address)
    return Incoming(
        dedup_key=key, mailbox_name=box.name, mailbox_address=box.address,
        message_id_header=msg.message_id_header, thread_id=msg.thread_id or msg.message_id_header,
        in_reply_to=msg.in_reply_to or str((msg.extra or {}).get("in_reply_to", "")),
        references=msg.references, from_email=msg.from_email.lower(), from_name=msg.from_name,
        to=list(msg.to), cc=list(msg.cc), subject=msg.subject, received_at=msg.received_at,
        language=str(detect_language(msg.body_text) or ""), body_text=msg.body_text,
        headers=_headers_of(msg), attachments=_attachment_rows(msg, key, settings))


def from_handoff(h: Any) -> Incoming:
    e = h.email
    headers = {k: "" for k in HEADER_KEYS}
    headers["Message-ID"] = str(e.get("message_id_header", ""))
    headers["In-Reply-To"] = str(e.get("in_reply_to", ""))
    headers["References"] = str(e.get("references", ""))
    if e.get("auto_submitted"):
        headers["Auto-Submitted"] = "auto-generated"
    box = h.mailbox
    return Incoming(
        dedup_key=h.dedup_key, mailbox_name=str(box.get("name", "")),
        mailbox_address=str(box.get("address", "")),
        message_id_header=str(e.get("message_id_header", "")),
        thread_id=str(e.get("thread_id", "")), in_reply_to=str(e.get("in_reply_to", "")),
        references=str(e.get("references", "")), from_email=str(e.get("from_email", "")).lower(),
        from_name=str(e.get("from_name", "")), to=list(e.get("to") or []), cc=list(e.get("cc") or []),
        subject=str(e.get("subject", "")), received_at=str(e.get("received_at", "")),
        language=str(e.get("language", "")), body_text=str(e.get("body_text", "")),
        headers=headers, attachments=[dict(a) for a in e.get("attachments") or []],
        handoff=h, route=dict(h.route))


# --------------------------------------------------------------------------
# the shared prefilter (12.8): auto mail, our own mail, newsletters
# --------------------------------------------------------------------------
def prefilter(inc: Incoming, own_addresses: set[str], ota_domains: list[str]) -> str | None:
    """A reason to ignore the email, or None. Same rules, same order, in all 9 repos."""
    h = {k.lower(): str(v or "").strip() for k, v in inc.headers.items()}
    domain = inc.from_email.split("@")[-1]
    is_ota = any(domain == d or domain.endswith("." + d) for d in ota_domains)
    if not is_ota:
        auto = h.get("auto-submitted", "")
        if auto and auto.lower() != "no":
            return f"auto mail (Auto-Submitted: {auto})"
        if h.get("x-autoreply") or h.get("x-autorespond"):
            return "auto mail (X-Autoreply)"
        if h.get("precedence", "").lower() in ("bulk", "junk", "list"):
            return f"auto mail (Precedence: {h['precedence']})"
        if AUTO_SUBJECT_RE.search(inc.subject or ""):
            return "auto mail (automatic reply subject)"
    if inc.from_email in own_addresses:
        return "our own mailbox"
    if h.get("list-unsubscribe") and not thread_match(inc):
        return "newsletter (List-Unsubscribe, no thread match)"
    return None


def thread_match(inc: Incoming) -> dict | None:
    """A threads/ row when this mail replies to something an agent of ours sent."""
    return handoff.thread_owner(inc.in_reply_to, inc.references)


def quote_id_in(inc: Incoming) -> str:
    m = QUOTE_ID_RE.search(f"{inc.subject}\n{inc.body_text}")
    return m.group(0) if m else ""


# --------------------------------------------------------------------------
# mailboxes
# --------------------------------------------------------------------------
def mailbox_adapter(settings: Settings, box: Mailbox):
    """The email adapter for one mailbox (imap: one per env_prefix; mock: the shared mock)."""
    if settings.systems.email.adapter == "imap":
        return ImapEmail.for_mailbox(settings, env_prefix=box.env_prefix, name=box.name,
                                     address=box.address)
    return get_email(settings)


def fetch_all(settings: Settings, cfg: AgentConfig, limit: int) -> list[tuple[Mailbox, EmailMessage]]:
    """Unread mail from every configured mailbox, read-only (the mailbox stays the team's)."""
    out: list[tuple[Mailbox, EmailMessage]] = []
    boxes = cfg.mailboxes or [Mailbox("reservations", settings.hotel.email, "")]
    if settings.systems.email.adapter != "imap":
        # One shared mock / gmail mailbox: file each message under the box it was sent to.
        for msg in get_email(settings).fetch_unread(limit=limit):
            wanted = {a.lower() for a in msg.to}
            box = next((b for b in boxes if b.address.lower() in wanted), boxes[0])
            out.append((box, msg))
        return out
    for box in boxes:
        for msg in mailbox_adapter(settings, box).fetch_unread(limit=limit):
            out.append((box, msg))
    return out


def own_addresses(settings: Settings, cfg: AgentConfig) -> set[str]:
    out = {m.address.lower() for m in cfg.mailboxes if m.address}
    if settings.hotel.email:
        out.add(settings.hotel.email.lower())
    return out
