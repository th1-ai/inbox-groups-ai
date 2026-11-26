#!/usr/bin/env python3
"""tools/doctor.py - is Inbox Groups AI configured and reachable right now?

    make doctor
    python3 tools/doctor.py

Runs the generic core checks (python, deps, config, .env, adapters, store,
knowledge) plus the group-specific ones: the agent config (guest sends locked to
draft), the four knowledge files, every mailbox, the PMS rates the quote reads,
the handoff folder and the prompt files. Exit 0 when nothing failed, 1 when a
FAIL line needs fixing. Never a traceback.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.adapters import get_pms  # noqa: E402
from core.config import ConfigError, Settings, load_settings, repo_root  # noqa: E402
from core.doctor import FAIL, PASS, WARN, Check, print_table, run_checks  # noqa: E402
from tools import handoff, intake  # noqa: E402
from tools.agent_config import load_agent_config  # noqa: E402
from tools.knowledge import (knowledge_path, load_contracts, load_fnb, load_pricing,  # noqa: E402
                             load_terms)

PROMPTS = ("gate", "extract", "reply")


def check_agent_config(settings: Settings) -> Check:
    try:
        cfg = load_agent_config(settings)
    except ConfigError as exc:
        return Check("agent config", FAIL, str(exc), "Fix config/agent.yaml (see config/agent.example.yaml).")
    g = cfg.groups
    return Check("agent config", PASS, f"intake {cfg.intake_mode}; groups {g.min_rooms}-{g.max_auto_rooms} rooms; "
                 f"guest sends locked to {cfg.reply_autonomy}")


def check_group_knowledge(settings: Settings) -> list[Check]:
    out = []
    loaders = (("group-pricing.yaml", load_pricing), ("fnb-packages.yaml", load_fnb),
               ("group-terms.md", load_terms), ("contracts.csv", load_contracts))
    for name, loader in loaders:
        path = knowledge_path(name)
        try:
            loader()
        except ConfigError as exc:
            out.append(Check(f"knowledge/{name}", FAIL, str(exc),
                             f"Copy knowledge/{path.stem.replace('.example', '')}.example{path.suffix} and edit it."))
            continue
        if ".example." in path.name:
            out.append(Check(f"knowledge/{name}", WARN, "using the shipped example values",
                             f"Copy {path.name} to knowledge/{name} and put in your own values before go-live."))
        else:
            out.append(Check(f"knowledge/{name}", PASS, "loaded"))
    for name in ("signature.md", "disclosure.md"):
        if not (repo_root() / "knowledge" / name).is_file():
            out.append(Check(f"knowledge/{name}", WARN, "not written yet",
                             f"Copy knowledge/{name.replace('.md', '.example.md')} and edit it before go-live."))
    return out


def check_mailboxes(settings: Settings) -> list[Check]:
    try:
        cfg = load_agent_config(settings)
    except ConfigError:
        return []
    out = []
    for box in cfg.mailboxes:
        try:
            health = intake.mailbox_adapter(settings, box).ping()
        except Exception as exc:  # noqa: BLE001 - doctor never shows a trace
            out.append(Check(f"mailbox {box.name}", FAIL, str(exc).splitlines()[0]))
            continue
        out.append(Check(f"mailbox {box.name}", PASS if health.ok else FAIL,
                         health.detail, health.fix_hint))
    return out


def check_rates(settings: Settings) -> Check:
    try:
        pms = get_pms(settings)
        rooms = pms.list_room_types()
        health = pms.ping()
    except Exception as exc:  # noqa: BLE001
        return Check("PMS rates and rooms", FAIL, str(exc).splitlines()[0],
                     "See docs/integrations.md: the quote reads rooms.csv and rates.csv (read only).")
    if not rooms:
        return Check("PMS rates and rooms", FAIL, "no room types found",
                     "Put rooms.csv and rates.csv in data/imports/ (columns in docs/integrations.md).")
    return Check("PMS rates and rooms", PASS if health.ok else WARN,
                 f"{len(rooms)} room types ({', '.join(r.id for r in rooms)})", health.fix_hint)


def check_handoff(settings: Settings) -> Check:
    try:
        handoff.configure(settings)
        cfg = load_agent_config(settings)
        if handoff.folder_ready():
            return Check("handoff folder", PASS, f"{handoff.handoff_dir()} (contract {handoff.CONTRACT})")
        status = WARN if cfg.intake_mode != "handoff" else FAIL
        return Check("handoff folder", status, f"{handoff.configured_dir()} not found",
                     "Run `python3 tools/handoff.py init`, or set intake.mode: imap. Standalone use "
                     "works without it; approved quotes cannot be shared with the follow-up agent.")
    except ConfigError as exc:
        return Check("handoff folder", FAIL, str(exc))


def check_prompts(_settings: Settings) -> Check:
    missing = [f"prompts/{n}.md" for n in PROMPTS if not (REPO_ROOT / "prompts" / f"{n}.md").is_file()]
    missing += [f"prompts/schemas/{n}.json" for n in ("gate", "extract", "reply")
                if not (REPO_ROOT / "prompts" / "schemas" / f"{n}.json").is_file()]
    if missing:
        return Check("prompts", FAIL, f"missing {', '.join(missing)}", "Restore them from git.")
    return Check("prompts", PASS, "gate, extract, reply and their schemas present")


def main() -> int:
    try:
        settings = load_settings()
    except ConfigError as exc:
        checks = run_checks(None) + [Check("config", FAIL, str(exc), "Fix config/hotel.yaml or config/agent.yaml.")]
        return print_table(checks, title="Inbox Groups AI - doctor")
    checks = run_checks(settings, extra=[check_agent_config, check_rates, check_handoff, check_prompts])
    checks += check_group_knowledge(settings) + check_mailboxes(settings)
    return print_table(checks, title="Inbox Groups AI - doctor")


if __name__ == "__main__":
    raise SystemExit(main())
