"""tools/knowledge.py - read the four group knowledge files.

    knowledge/group-pricing.yaml   size bands, season overrides, floors, tax
    knowledge/fnb-packages.yaml    meals: price per person and minimum guests
    knowledge/contracts.csv        corporate contracts (company, domain, rate, dates)
    knowledge/group-terms.md       deposit and policy text (numbers in the header)

Your own copy wins; if it is missing, the `.example` file next to it is used so
`make demo` works on a fresh clone. Prices are Decimals so totals add up exactly.
"""

from __future__ import annotations

import csv
from decimal import Decimal, InvalidOperation
from pathlib import Path

import yaml

from core.config import ConfigError, repo_root
from core.templates import split_frontmatter
from tools.group_engine import Contract, Fnb, FnbPackage, Pricing, Terms, money


def knowledge_path(name: str) -> Path:
    base = repo_root() / "knowledge"
    path = base / name
    if not path.exists():
        example = base / f"{path.stem}.example{path.suffix}"
        if example.exists():
            return example
    return path


def _yaml(name: str) -> dict:
    path = knowledge_path(name)
    if not path.is_file():
        raise ConfigError(f"knowledge/{name} is missing. Copy knowledge/{Path(name).stem}"
                          f".example{Path(name).suffix} to knowledge/{name} and fill it in.")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" (line {mark.line + 1})" if mark else ""
        raise ConfigError(f"{path.name}{where}: invalid YAML. Use two spaces, no tabs.") from None
    if not isinstance(data, dict):
        raise ConfigError(f"{path.name} must be a YAML mapping")
    return data


def load_pricing() -> Pricing:
    raw = _yaml("group-pricing.yaml")
    bands = raw.get("size_bands") or []
    if not bands:
        raise ConfigError("knowledge/group-pricing.yaml needs at least one entry under size_bands")
    return Pricing(
        size_bands=[dict(b) for b in bands],
        season_overrides=[dict(s) for s in raw.get("season_overrides") or []],
        floors={str(k): float(v) for k, v in (raw.get("floor_per_room_night") or {}).items()},
        default_floor=float(raw.get("default_floor") or 0),
        tax_pct=float(raw.get("tax_pct") or 0),
        tax_label=str(raw.get("tax_label") or "Taxes and fees"))


def load_fnb() -> Fnb:
    raw = _yaml("fnb-packages.yaml")
    packages = {}
    for key, entry in (raw.get("packages") or {}).items():
        try:
            packages[str(key)] = FnbPackage(
                key=str(key), label=str(entry.get("label") or key).strip(),
                price_per_person=money(entry.get("price_per_person", 0)),
                min_guests=int(entry.get("min_guests", 1)))
        except (InvalidOperation, TypeError, ValueError):
            raise ConfigError(f"knowledge/fnb-packages.yaml: package '{key}' needs a number "
                              f"for price_per_person and min_guests") from None
    return Fnb(packages=packages, breakfast_included_in_rate=bool(raw.get("breakfast_included_in_rate")))


def load_terms() -> tuple[Terms, str]:
    """(numbers, policy text for the prompt)."""
    path = knowledge_path("group-terms.md")
    if not path.is_file():
        raise ConfigError("knowledge/group-terms.md is missing. Copy "
                          "knowledge/group-terms.example.md and fill it in.")
    meta, body = split_frontmatter(path.read_text(encoding="utf-8"))
    return Terms(deposit_pct=float(meta.get("deposit_pct", 25)),
                 deposit_due_days=int(meta.get("deposit_due_days", 14))), body.strip()


def load_contracts() -> list[Contract]:
    path = knowledge_path("contracts.csv")
    if not path.is_file():
        return []
    out = []
    with path.open(newline="", encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            if not (row.get("company") or "").strip():
                continue
            out.append(Contract(
                company=row["company"].strip(), email_domain=(row.get("email_domain") or "").strip(),
                room_type_id=(row.get("room_type_id") or "").strip(),
                rate=money(row.get("rate") or 0), valid_from=(row.get("valid_from") or "").strip(),
                valid_to=(row.get("valid_to") or "").strip(),
                breakfast_included=(row.get("breakfast_included") or "").strip().lower() in
                ("1", "true", "yes", "y"), notes=(row.get("notes") or "").strip()))
    return out
