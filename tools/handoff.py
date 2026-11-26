#!/usr/bin/env python3
"""tools/handoff.py - the shared handoff folder, contract `inbox-handoff/1`.

Same module name and public functions in all 9 Inbox Engine repos:

    dedup_key(msg, mailbox_address)      resolve_intake(settings)
    write_heartbeat(code)                claim_email(dedup_key, owner, handoff_id)
    claim_next(code)                     finish(handoff, result)
    return_to_router(handoff, reason)    register_thread(message_id, agent, item_id, quote_id)
    write_quote(quote)                   read_quotes(status="open")
    update_quote(quote_id, **fields)

Rules: every write is atomic (tmp/ + fsync + os.replace); a claim is an
exclusive rename or an O_EXCL create; nothing is written on --dry-run.
Call `configure(settings)` once per run; without it the settings are loaded
from the config files.

    python3 tools/handoff.py init     create the folder skeleton (no router needed)
    python3 tools/handoff.py status   what is in the folder
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.config import Settings, load_settings  # noqa: E402
from core.log import get_logger  # noqa: E402
from tools.agent_config import (AGENT_CODE, AGENT_SLUG, AGENT_VERSION,  # noqa: E402
                                load_agent_config)

CONTRACT = "inbox-handoff/1"
ROUTER_SLUG = "inbox-router-ai"
log = get_logger("handoff")

_settings: Settings | None = None


class HandoffError(RuntimeError):
    """A readable, one-line problem with the handoff folder."""


# --------------------------------------------------------------------------
# the `result` object (spec 12.5). This block is byte-identical in all 9 repos.
# --------------------------------------------------------------------------
RESULT_KEYS = ("outcome", "by", "item_id", "review_status", "summary", "quote_id", "at")
OUTCOMES = ("drafted", "sent", "needs_human", "skipped", "failed")


def normalize_result(result: dict | None, by: str, at: str) -> dict:
    """Every key of spec 12.5 present; `item_id` is the core.store id as a string ("" = none).

    Unknown extra keys are kept. `at` is the time of this result.
    """
    out = {"outcome": "drafted", "by": by, "item_id": "", "review_status": "",
           "summary": "", "quote_id": "", **dict(result or {})}
    out["by"] = str(out.get("by") or by)
    out["item_id"] = "" if out.get("item_id") is None else str(out["item_id"])
    out["review_status"] = str(out.get("review_status") or "")
    out["summary"] = str(out.get("summary") or "")
    out["quote_id"] = str(out.get("quote_id") or "")
    out["at"] = at
    return out


def returned_result(reason: str, by: str, at: str) -> dict:
    """The `result` of a returned file: outcome `skipped`, the reason in `summary`."""
    return normalize_result({"outcome": "skipped", "review_status": "skipped",
                             "summary": reason[:300]}, by, at)


def forced_dir(settings: Any) -> str:
    """`INBOX_HANDOFF_DIR` from the environment wins over `handoff.dir`; ignored in `make demo`."""
    if getattr(settings, "demo", False):
        return ""
    return os.environ.get("INBOX_HANDOFF_DIR", "").strip()


def configure(settings: Settings) -> None:
    """Remember the settings for this run (dry-run flag, folder, timezone)."""
    global _settings
    _settings = settings


def _s() -> Settings:
    global _settings
    if _settings is None:
        _settings = load_settings()
    return _settings


# --------------------------------------------------------------------------
# time and paths
# --------------------------------------------------------------------------
def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _iso(dt: datetime | None = None) -> str:
    return (dt or _now()).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None


def _local_date() -> str:
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo(_s().hotel.timezone)).date().isoformat()
    except Exception:  # unknown zone name: fall back to UTC
        return _now().date().isoformat()


def configured_dir() -> str:
    """The folder exactly as written in config (used in error messages)."""
    return str(load_agent_config(_s()).handoff_get("dir", "../inbox-handoff"))


def handoff_dir() -> Path:
    path = Path(forced_dir(_s()) or configured_dir()).expanduser()
    if not path.is_absolute():
        path = _s().root / path
    return path.resolve()


def folder_ready() -> bool:
    d = handoff_dir()
    return d.is_dir() and (d / "CONTRACT").is_file()


def _dry() -> bool:
    return bool(_s().dry_run)


def _atomic_write(path: Path, obj: dict) -> None:
    """tmp/<name>.<pid>.tmp -> flush -> fsync -> os.replace."""
    tmp_dir = handoff_dir() / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = tmp_dir / f"{path.name}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


# --------------------------------------------------------------------------
# keys (identical in all 9 repos)
# --------------------------------------------------------------------------
def _get(obj: Any, name: str, default: Any = "") -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _hash16(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _bare_id(message_id: str) -> str:
    return str(message_id or "").strip().strip("<>").strip().lower()


def dedup_key(msg: Any, mailbox_address: str) -> str:
    """First 16 hex of sha256(lower(mailbox) + "\\n" + lower(message-id without < >)).

    No Message-ID: sha256(lower(from) + "\\n" + subject + "\\n" + received_at +
    "\\n" + body_text[:500]).
    """
    mid = _bare_id(_get(msg, "message_id_header", "") or _get(msg, "message_id", ""))
    if mid:
        return _hash16(f"{str(mailbox_address).lower()}\n{mid}")
    return _hash16("\n".join([str(_get(msg, "from_email", "")).lower(),
                              str(_get(msg, "subject", "")),
                              str(_get(msg, "received_at", "")),
                              str(_get(msg, "body_text", ""))[:500]]))


def thread_key(message_id: str) -> str:
    return _hash16(_bare_id(message_id))


def handoff_id_for(key: str, hop: int = 1) -> str:
    return f"ho_{key}_{hop}"


# --------------------------------------------------------------------------
# the handoff object
# --------------------------------------------------------------------------
@dataclass
class Handoff:
    """One handoff file: the dict as written plus where it lives now."""

    data: dict
    path: Path
    code: str = AGENT_CODE
    extra: dict = field(default_factory=dict)

    @property
    def handoff_id(self) -> str:
        return str(self.data.get("handoff_id", ""))

    @property
    def dedup_key(self) -> str:
        return str(self.data.get("dedup_key", ""))

    @property
    def email(self) -> dict:
        return self.data.get("email") or {}

    @property
    def route(self) -> dict:
        return self.data.get("route") or {}

    @property
    def mailbox(self) -> dict:
        return self.data.get("mailbox") or {}


def _stamp(data: dict, status: str, note: str, by: str = AGENT_SLUG) -> None:
    now = _iso()
    data["status"] = status
    data["updated_at"] = now
    data.setdefault("history", []).append({"at": now, "by": by, "status": status, "note": note})


def _valid(data: dict | None, path: Path) -> bool:
    if data is None:
        return False
    if data.get("contract") != CONTRACT:
        log.warn("handoff file with another contract left untouched", file=path.name,
                 contract=str(data.get("contract")))
        return False
    return True


# --------------------------------------------------------------------------
# intake mode
# --------------------------------------------------------------------------
def _heartbeat_age_minutes(path: Path) -> float | None:
    data = _read_json(path)
    at = _parse_iso(data.get("at", "")) if data else None
    if at is None:
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return (_now() - at).total_seconds() / 60.0


def _contract_ok(directory: Path) -> bool:
    try:
        return (directory / "CONTRACT").read_text(encoding="utf-8").strip() == CONTRACT
    except OSError:
        return False


def resolve_intake(settings: Settings) -> str:
    """Return "handoff" or "imap" and log the choice."""
    configure(settings)
    cfg = load_agent_config(settings)
    directory = handoff_dir()
    if cfg.intake_mode == "imap":
        log.info("intake: imap (intake.mode is imap)")
        return "imap"
    if cfg.intake_mode == "handoff":
        if not directory.is_dir() or not _contract_ok(directory):
            raise HandoffError(f"handoff folder {configured_dir()} not found: run "
                               f"inbox-router-ai setup or set intake.mode: imap")
        log.info("intake: handoff (intake.mode is handoff)")
        return "handoff"
    limit = float(cfg.handoff_get("router_stale_minutes", 15))
    age = _heartbeat_age_minutes(directory / "router.heartbeat.json") \
        if _contract_ok(directory) else None
    if age is not None and age <= limit:
        log.info(f"intake: handoff (router seen {int(age)} min ago)")
        return "handoff"
    log.info("intake: imap (no router heartbeat in the handoff folder)" if age is None
             else f"intake: imap (router last seen {int(age)} min ago)")
    return "imap"


def init_folder() -> Path:
    """Create the folder skeleton. Never overwrites an existing CONTRACT."""
    directory = handoff_dir()
    for sub in ("tmp", "claims", "threads", "agents", "quotes", "attachments", "returned",
                "human", f"queue/{AGENT_CODE}", f"claimed/{AGENT_CODE}", f"done/{AGENT_CODE}"):
        (directory / sub).mkdir(parents=True, exist_ok=True)
    if not (directory / "CONTRACT").exists():
        (directory / "CONTRACT").write_text(CONTRACT + "\n", encoding="utf-8")
    return directory


# --------------------------------------------------------------------------
# heartbeat, claims, threads
# --------------------------------------------------------------------------
def write_heartbeat(code: str = AGENT_CODE) -> Path | None:
    """agents/<code>.heartbeat.json on every pass, in any intake mode."""
    if _dry() or not folder_ready():
        return None
    path = handoff_dir() / "agents" / f"{code}.heartbeat.json"
    _atomic_write(path, {"at": _iso(), "slug": AGENT_SLUG, "version": AGENT_VERSION,
                         "mode": _s().mode})
    return path


def claim_owner(key: str) -> str | None:
    data = _read_json(handoff_dir() / "claims" / f"{key}.json")
    return str(data.get("owner", "")) if data else None


def claim_email(key: str, owner: str, handoff_id: str) -> bool:
    """Exclusive create of claims/<key>.json. False when another owner holds it.

    No shared folder yet (standalone use): nothing to conflict with, so True.
    Dry-run: reads only. The same owner asking twice gets True.
    """
    if not folder_ready():
        return True
    path = handoff_dir() / "claims" / f"{key}.json"
    existing = claim_owner(key)
    if existing is not None:
        return existing == owner
    if _dry():
        return True
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        return claim_owner(key) == owner
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"dedup_key": key, "owner": owner, "handoff_id": handoff_id, "at": _iso()}, fh)
        fh.flush()
        os.fsync(fh.fileno())
    return True


def register_thread(message_id: str, agent: str, item_id: Any, quote_id: str = "") -> Path | None:
    """threads/<thread_key>.json: a Message-ID we sent, and which agent sent it."""
    if _dry() or not folder_ready() or not _bare_id(message_id):
        return None
    path = handoff_dir() / "threads" / f"{thread_key(message_id)}.json"
    _atomic_write(path, {"message_id": message_id, "agent": agent, "item_id": str(item_id),
                         "quote_id": quote_id, "at": _iso()})
    return path


def thread_owner(*message_ids: str) -> dict | None:
    """The threads/ row for the first of these Message-IDs we have sent, else None."""
    if not folder_ready():
        return None
    for raw in message_ids:
        for token in str(raw or "").split():
            data = _read_json(handoff_dir() / "threads" / f"{thread_key(token)}.json")
            if data:
                return data
    return None


# --------------------------------------------------------------------------
# queue -> claimed -> done | returned
# --------------------------------------------------------------------------
def claim_next(code: str = AGENT_CODE, limit: int | None = None) -> list[Handoff]:
    """Claim queued files for `code` (atomic rename) and return them.

    Files this agent already claimed earlier and has not finished come back too,
    so a run that stopped half way (for example on an interactive prompt)
    resumes. Dry-run: the same list, but nothing is renamed or rewritten.
    """
    base = handoff_dir()
    out: list[Handoff] = []
    claimed_dir = base / "claimed" / code
    for path in sorted(claimed_dir.glob("*.json")) if claimed_dir.is_dir() else []:
        data = _read_json(path)
        if _valid(data, path):
            out.append(Handoff(data, path, code))
    queue_dir = base / "queue" / code
    for path in sorted(queue_dir.glob("*.json")) if queue_dir.is_dir() else []:
        if limit is not None and len(out) >= limit:
            break
        data = _read_json(path)
        if not _valid(data, path):
            continue
        if _dry():
            out.append(Handoff(data, path, code))
            continue
        target = claimed_dir / path.name
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.rename(path, target)
        except FileNotFoundError:
            continue  # another process took it
        _stamp(data, "claimed", "claimed by the agent")
        _atomic_write(target, data)
        out.append(Handoff(data, target, code))
    return out


def _result(handoff: Handoff, result: dict) -> dict:
    return normalize_result(result, AGENT_SLUG, _iso())


def finish(handoff: Handoff, result: dict) -> Path | None:
    """Write done/<code>/<date>/<id>.json with `result`; remove the claimed copy.

    Calling it again on a done file rewrites it in place (the latest truth).
    """
    if _dry():
        return None
    data = dict(handoff.data)
    data["result"] = _result(handoff, result)
    _stamp(data, "done", f"{data['result'].get('outcome', '')}: {data['result'].get('summary', '')}")
    if handoff.path.parent.parent.name == "done" or handoff.path.parent.parent.parent.name == "done":
        target = handoff.path
    else:
        target = handoff_dir() / "done" / handoff.code / _local_date() / f"{handoff.handoff_id}.json"
    _atomic_write(target, data)
    if target != handoff.path:
        try:
            handoff.path.unlink()
        except FileNotFoundError:
            pass
    handoff.data, handoff.path = data, target
    return target


def return_to_router(handoff: Handoff, reason: str) -> Path | None:
    """returned/<id>.json: not mine or cannot do. The router decides what next."""
    if _dry():
        return None
    data = dict(handoff.data)
    data["result"] = returned_result(reason, AGENT_SLUG, _iso())
    _stamp(data, "returned", reason)
    target = handoff_dir() / "returned" / f"{handoff.handoff_id}.json"
    _atomic_write(target, data)
    if target != handoff.path:
        try:
            handoff.path.unlink()
        except FileNotFoundError:
            pass
    handoff.data, handoff.path = data, target
    return target


def find_handoff(handoff_id: str, code: str = AGENT_CODE) -> Handoff | None:
    """Locate a handoff file by id (done folders first, then claimed)."""
    if not handoff_id or not folder_ready():
        return None
    base = handoff_dir()
    for pattern in (f"done/{code}/*/{handoff_id}.json", f"claimed/{code}/{handoff_id}.json"):
        for path in sorted(base.glob(pattern)):
            data = _read_json(path)
            if _valid(data, path):
                return Handoff(data, path, code)
    return None


def refresh_done(handoff_id: str, note: str, **result_fields: Any) -> bool:
    """Rewrite a done file after a review decision. False when there is none."""
    if _dry():
        return False
    found = find_handoff(handoff_id)
    if found is None or found.data.get("status") != "done":
        return False
    result = dict(found.data.get("result") or {})
    result.update({k: v for k, v in result_fields.items() if v is not None})
    result["at"] = _iso()
    found.data["result"] = result
    _stamp(found.data, "done", note)
    _atomic_write(found.path, found.data)
    return True


# --------------------------------------------------------------------------
# quotes
# --------------------------------------------------------------------------
def _quote_path(quote_id: str) -> Path:
    safe = "".join(c for c in quote_id if c.isalnum() or c in "-_")
    return handoff_dir() / "quotes" / f"{safe}.json"


def write_quote(quote: dict) -> Path | None:
    """quotes/<quote_id>.json for an approved quote. None when nothing is written."""
    if _dry() or not folder_ready() or not quote.get("quote_id"):
        return None
    data = dict(quote)
    data["contract"] = CONTRACT
    data.setdefault("status", "open")
    data.setdefault("chases", [])
    data.setdefault("closed_reason", "")
    data["updated_at"] = _iso()
    path = _quote_path(str(data["quote_id"]))
    _atomic_write(path, data)
    return path


def read_quotes(status: str | None = "open") -> list[dict]:
    """Every quote file with this status (None = all), oldest first."""
    if not folder_ready():
        return []
    rows = []
    for path in sorted((handoff_dir() / "quotes").glob("*.json")):
        data = _read_json(path)
        if data and data.get("contract") == CONTRACT and (status is None or data.get("status") == status):
            rows.append(data)
    return rows


def update_quote(quote_id: str, **fields: Any) -> dict | None:
    """Read-modify-write one quote file. Unknown keys stay. None if it is missing."""
    if _dry() or not folder_ready():
        return None
    path = _quote_path(quote_id)
    data = _read_json(path)
    if not data:
        return None
    data.update(fields)
    data["updated_at"] = _iso()
    _atomic_write(path, data)
    return data


# --------------------------------------------------------------------------
# housekeeping
# --------------------------------------------------------------------------
def sweep(code: str = AGENT_CODE) -> int:
    """Delete this agent's old done files and claims older than retention_days."""
    if _dry() or not folder_ready():
        return 0
    days = float(load_agent_config(_s()).handoff_get("retention_days", 30))
    cutoff = time.time() - days * 86400
    removed = 0
    base = handoff_dir()
    for path in list((base / "done" / code).glob("*/*.json")):
        if path.stat().st_mtime < cutoff:
            path.unlink()
            removed += 1
    for path in list((base / "claims").glob("*.json")):
        data = _read_json(path)
        if data and data.get("owner") == AGENT_SLUG and path.stat().st_mtime < cutoff:
            path.unlink()
            removed += 1
    return removed


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["init", "status"])
    args = parser.parse_args(argv)
    try:
        settings = load_settings()
        configure(settings)
        if args.command == "init":
            print(f"handoff folder ready: {init_folder()}")
            return 0
        if not folder_ready():
            print(f"handoff folder {configured_dir()} not found. "
                  f"Run `python3 tools/handoff.py init` or set intake.mode: imap.")
            return 1
        base = handoff_dir()
        print(f"folder: {base}")
        for label, pattern in (("queued", f"queue/{AGENT_CODE}/*.json"),
                               ("claimed", f"claimed/{AGENT_CODE}/*.json"),
                               ("done", f"done/{AGENT_CODE}/*/*.json"),
                               ("quotes", "quotes/*.json")):
            print(f"  {label:<8}{len(list(base.glob(pattern)))}")
        return 0
    except Exception as exc:  # noqa: BLE001 - one readable line, never a trace
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
