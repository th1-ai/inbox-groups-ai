"""Shared helpers for the group agent tests (plain functions, no fixtures magic)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.adapters import get_email
from core.config import load_settings
from core.store import Store
from tools import handoff, intake, pipeline, quotes
from tools.agent_config import load_agent_config


def make_ctx(tmp_path, handoff_dir=None, intake_mode=None, mutate=None):
    """(settings, cfg, store) on the shipped example config, mock everything."""
    settings = load_settings(provider="mock", mode="shadow")
    settings.agent.setdefault("handoff", {})["dir"] = str(handoff_dir or (tmp_path / "no-handoff"))
    if intake_mode:
        settings.agent.setdefault("intake", {})["mode"] = intake_mode
    if mutate:
        mutate(settings)
    cfg = load_agent_config(settings)
    store = Store(settings, path=tmp_path / "groups.db")
    store.migrate(quotes.SCHEMA)
    handoff.configure(settings)
    return settings, cfg, store


def inbox(settings, cfg):
    """Every fixture email as an Incoming, in file order."""
    return [intake.from_message(m, b, settings) for b, m in intake.fetch_all(settings, cfg, 50)]


def run_all(settings, cfg, store, mode="imap"):
    """Process every fixture email; returns {fixture_id: Result}."""
    out = {}
    for inc in inbox(settings, cfg):
        out[inc.fixture_id] = pipeline.process(settings, store, cfg, inc, mode=mode, provider="mock")
    return out


def fixture_incoming(settings, cfg, fixture_id):
    return next(i for i in inbox(settings, cfg) if i.fixture_id == fixture_id)


def copy_handoff_fixture(tmp_path) -> Path:
    import shutil
    from core.config import repo_root
    dest = tmp_path / "inbox-handoff"
    shutil.copytree(repo_root() / "fixtures" / "handoff" / "inbox-handoff", dest)
    handoff.configure(handoff._s())
    return dest


def draft_of(item) -> dict:
    return item.draft or {}
