"""tools/group_engine.py - the group quote, by rules. No I/O, no model.

Every number comes from a formula over the request, the rates and your
knowledge files, and every step leaves one line in `QuoteBuild.explain` that a
person can check ("Double 14 May: BAR 239 x 0.88 = 210.32 -> 210 (floor 180)").
The total always equals the sum of the lines (`assert_total_invariant`).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

DISCOUNT_RE = re.compile(r"(%|discount|off the total|better price|come down|budget is tight|cheaper)", re.I)
DIETARY_RE = re.compile(r"(coeliac|celiac|gluten|allerg|vegan|vegetarian|dietar|nut[- ]free|halal|kosher)", re.I)

MEALS = ("breakfast", "lunch", "dinner", "coffee_break")
D0, D2 = Decimal("1"), Decimal("0.01")


def money(value: Any) -> Decimal:
    return Decimal(str(value))


def round_units(value: Decimal) -> Decimal:
    """Whole currency units, half up (never banker's rounding)."""
    return value.quantize(D0, rounding=ROUND_HALF_UP)


def round_cents(value: Decimal) -> Decimal:
    return value.quantize(D2, rounding=ROUND_HALF_UP)


def fmt_money(value: Any, currency: str) -> str:
    d = money(value)
    text = f"{d:,.0f}" if d == d.to_integral_value() else f"{d:,.2f}"
    return f"{currency} {text}"


def day_label(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d.day} {d.strftime('%b')}"


# --------------------------------------------------------------------------
# inputs
# --------------------------------------------------------------------------
@dataclass
class Params:
    min_rooms: int = 5
    max_auto_rooms: int = 40
    max_share_of_available: float = 0.30
    release_days: int = 21
    attrition_pct: float = 10.0
    option_days: int = 7
    guests_per_room_default: float = 2.0
    default_room_type: str = "double"


@dataclass
class Pricing:
    """knowledge/group-pricing.yaml."""

    size_bands: list[dict] = field(default_factory=list)       # min_rooms, max_rooms, discount
    season_overrides: list[dict] = field(default_factory=list)  # label, from, to, discount
    floors: dict = field(default_factory=dict)                  # room_type_id -> floor
    default_floor: float = 0.0
    tax_pct: float = 0.0
    tax_label: str = "Taxes and fees"


@dataclass
class FnbPackage:
    key: str
    label: str
    price_per_person: Decimal
    min_guests: int = 1


@dataclass
class Fnb:
    packages: dict[str, FnbPackage] = field(default_factory=dict)
    breakfast_included_in_rate: bool = False


@dataclass
class Terms:
    """knowledge/group-terms.md front matter."""

    deposit_pct: float = 25.0
    deposit_due_days: int = 14


@dataclass
class Contract:
    company: str = ""
    email_domain: str = ""
    room_type_id: str = ""
    rate: Decimal = Decimal("0")
    valid_from: str = ""
    valid_to: str = ""
    breakfast_included: bool = False
    notes: str = ""


@dataclass
class Night:
    """One date x room type from the PMS: BAR price and rooms still available."""

    date: str
    room_type_id: str
    price: Decimal
    available: int
    closed: bool = False


@dataclass
class Meal:
    meal: str
    days: int = 1
    guests: int = 0


@dataclass
class Request:
    arrival: str
    departure: str
    rooms: int = 0
    rooms_by_night: dict = field(default_factory=dict)   # iso date -> rooms
    room_nights: int = 0
    room_mix: dict = field(default_factory=dict)         # room_type_id -> count
    guests: int = 0
    meals: list[Meal] = field(default_factory=list)
    company: str = ""
    sender_email: str = ""
    dietary: list[str] = field(default_factory=list)
    asks_discount: bool = False
    quote_date: str = ""


# --------------------------------------------------------------------------
# outputs
# --------------------------------------------------------------------------
@dataclass
class Line:
    kind: str            # room | fnb | tax
    date: str
    label: str
    qty: float
    unit_price: float
    amount: float
    explain: str = ""


@dataclass
class Flag:
    code: str
    text: str


@dataclass
class QuoteBuild:
    lines: list[Line] = field(default_factory=list)
    rooms_total: Decimal = Decimal("0")
    fnb_total: Decimal = Decimal("0")
    taxes: Decimal = Decimal("0")
    total: Decimal = Decimal("0")
    peak_rooms: int = 0
    guests: int = 0
    nights: list[str] = field(default_factory=list)
    contract_id: str = ""
    flags: list[Flag] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    unavailable: list[str] = field(default_factory=list)
    explain: list[str] = field(default_factory=list)
    terms: dict = field(default_factory=dict)
    action: str = "quote"   # quote | return_to_router | incomplete
    action_reason: str = ""

    @property
    def needs_human(self) -> bool:
        return bool(self.flags)

    @property
    def amounts(self) -> set[Decimal]:
        """Every amount the draft may mention."""
        out = {money(x.amount) for x in self.lines} | {money(x.unit_price) for x in self.lines}
        out |= {self.rooms_total, self.fnb_total, self.taxes, self.total}
        out |= {money(v) for k, v in self.terms.items() if k.endswith("_amount")}
        return {round_cents(x) for x in out}


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def stay_nights(arrival: str, departure: str) -> list[str]:
    a, d = date.fromisoformat(arrival), date.fromisoformat(departure)
    return [(a + timedelta(days=i)).isoformat() for i in range(max(0, (d - a).days))]


def allocate(count: int, mix: dict, default_type: str) -> dict[str, int]:
    """Split `count` rooms over room types by `mix` (largest remainder)."""
    mix = {k: int(v) for k, v in (mix or {}).items() if int(v) > 0}
    if count <= 0:
        return {}
    if not mix:
        return {default_type: count}
    total = sum(mix.values())
    if total == count:
        return dict(mix)
    raw = {k: count * v / total for k, v in mix.items()}
    base = {k: math.floor(v) for k, v in raw.items()}
    left = count - sum(base.values())
    order = sorted(raw, key=lambda k: (raw[k] - base[k], mix[k]), reverse=True)
    for k in order[:left]:
        base[k] += 1
    return {k: v for k, v in base.items() if v > 0}


def size_discount(rooms: int, pricing: Pricing) -> tuple[Decimal, str]:
    bands = sorted(pricing.size_bands, key=lambda b: int(b.get("min_rooms", 0)))
    chosen = None
    for band in bands:
        if rooms >= int(band.get("min_rooms", 0)):
            chosen = band
    if chosen is None:
        return Decimal("0"), "no size band"
    return money(chosen.get("discount", 0)), f"{chosen.get('min_rooms')}-{chosen.get('max_rooms')} rooms"


def season_for(day: str, pricing: Pricing) -> dict | None:
    for entry in pricing.season_overrides:
        if str(entry.get("from", "")) <= day <= str(entry.get("to", "")):
            return entry
    return None


def match_contract(contracts: list[Contract], sender_email: str, company: str) -> list[Contract]:
    """Contracts for this sender: by email domain first, then by company name."""
    domain = sender_email.split("@")[-1].lower() if "@" in sender_email else ""
    by_domain = [c for c in contracts if domain and c.email_domain.lower() == domain]
    if by_domain:
        return by_domain
    name = company.strip().lower()
    return [c for c in contracts if name and c.company.strip().lower() == name]


def peak_of(req: Request, nights: list[str]) -> int:
    if req.rooms_by_night:
        return max([int(req.rooms_by_night.get(n, 0)) for n in nights] or [0])
    if req.rooms:
        return int(req.rooms)
    if req.room_nights and nights:
        return math.ceil(req.room_nights / len(nights))
    return 0


# --------------------------------------------------------------------------
# the quote
# --------------------------------------------------------------------------
def build_quote(req: Request, params: Params, pricing: Pricing, fnb: Fnb, terms: Terms,
                contracts: list[Contract], inventory: list[Night], currency: str,
                room_names: dict | None = None) -> QuoteBuild:
    """Steps 3 to 9 of the spec. Pure: the same inputs give the same quote."""
    room_names = room_names or {}
    out = QuoteBuild()
    nights = stay_nights(req.arrival, req.departure)
    out.nights = nights
    if not nights:
        out.action, out.action_reason = "incomplete", "arrival and departure dates are missing or wrong"
        return out
    peak = peak_of(req, nights)
    guests = int(req.guests or 0)
    if peak == 0 and guests:
        peak = math.ceil(guests / max(params.guests_per_room_default, 1))
        out.notes.append(f"Room count assumed from {guests} guests.")
    out.peak_rooms = peak
    if peak == 0:
        out.action, out.action_reason = "incomplete", "the request gives no room count"
        return out
    if peak < params.min_rooms:
        out.action = "return_to_router"
        out.action_reason = f"under {params.min_rooms} rooms: enquiry desk"
        return out
    if not guests:
        guests = math.ceil(peak * params.guests_per_room_default)
        out.notes.append(f"Guest count assumed: {params.guests_per_room_default:g} per room.")
        if req.meals:
            out.flags.append(Flag("guests_unknown", "guest count not given and meals were asked for"))
    out.guests = guests
    if peak > params.max_auto_rooms:
        out.flags.append(Flag("size", f"block above {params.max_auto_rooms} rooms ({peak} asked)"))
    if req.asks_discount:
        out.flags.append(Flag("discount", "guest asked for a better price"))

    def name_of(rt: str) -> str:
        return room_names.get(rt) or rt.replace("_", " ").title()

    by_key = {(n.date, n.room_type_id): n for n in inventory}
    matched = match_contract(contracts, req.sender_email, req.company)
    contract_ok = False
    if matched:
        lo = min(c.valid_from for c in matched)
        hi = max(c.valid_to for c in matched)
        inside = all(any(c.valid_from <= n <= c.valid_to for c in matched) for n in nights)
        contract_ok = inside
        out.contract_id = matched[0].company
        if not inside:
            out.flags.append(Flag("contract_dates", f"contract with {matched[0].company} runs "
                                  f"{lo} to {hi} and the stay is not inside it"))
            out.explain.append("Contract found but the stay is outside its dates: group rate used.")
        else:
            out.explain.append(f"Contract found: {matched[0].company}, {lo} to {hi}.")

    rooms_total = Decimal("0")
    worst_share, worst_day = 0.0, ""
    crossing = any(season_for(n, pricing) for n in nights) and any(not season_for(n, pricing) for n in nights)
    for day in nights:
        wanted = int(req.rooms_by_night.get(day, 0)) if req.rooms_by_night else peak
        alloc = allocate(wanted, req.room_mix, params.default_room_type)
        available_total = sum(n.available for (d, _), n in by_key.items() if d == day and not n.closed)
        if wanted:
            share = wanted / available_total if available_total else 9.99
            if share > worst_share:
                worst_share, worst_day = share, day
        for rt, count in alloc.items():
            row = by_key.get((day, rt))
            label = f"{name_of(rt)} {day_label(day)}"
            if row is None:
                season = season_for(day, pricing) or next(
                    (e for e in pricing.season_overrides
                     if any(season_for(n, pricing) is e for n in nights)), {})
                where = (f" (stay crosses the {season.get('label', 'season')} boundary)"
                         if crossing else "")
                out.flags.append(Flag("no_rate", f"no rate for {name_of(rt)} on {day_label(day)}{where}"))
                out.unavailable.append(f"{name_of(rt)} on {day_label(day)}: no rate")
                continue
            if row.closed or count > row.available:
                out.flags.append(Flag("no_availability", f"{name_of(rt)} on {day_label(day)}: "
                                      f"{count} asked, {0 if row.closed else row.available} available"))
                out.unavailable.append(f"{name_of(rt)} on {day_label(day)}: "
                                       f"{count} asked, {0 if row.closed else row.available} available")
                continue
            contract_rate = None
            if contract_ok:
                for c in matched:
                    if c.room_type_id in (rt, "*", "") and c.valid_from <= day <= c.valid_to:
                        contract_rate = c.rate
                        break
            if contract_rate is not None:
                unit = round_units(contract_rate)
                why = f"{label}: contract rate {unit}"
            else:
                bar = row.price
                season = season_for(day, pricing)
                if season is not None:
                    disc = money(season.get("discount", 0))
                    basis = f"season override {season.get('label', '')}".strip()
                else:
                    disc, basis = size_discount(peak, pricing)
                raw = bar * (Decimal("1") - disc)
                unit = round_units(raw)
                floor = money(pricing.floors.get(rt, pricing.default_floor) or 0)
                why = f"{label}: BAR {bar:g} x {Decimal('1') - disc:g} = {raw:.2f} -> {unit:g}"
                if unit < floor:
                    why += f" lifted to floor {floor:g}"
                    unit = floor
                else:
                    why += f" (floor {floor:g})"
                why += f" [{basis}]"
            amount = unit * count
            rooms_total += amount
            out.lines.append(Line("room", day, name_of(rt), count, float(unit), float(amount), why))
            out.explain.append(why)
    out.rooms_total = rooms_total
    if worst_share > params.max_share_of_available:
        out.flags.append(Flag("displacement", f"group takes {worst_share * 100:.0f}% of what is left "
                              f"on {day_label(worst_day)}"))

    # food and beverage
    fnb_total = Decimal("0")
    seen: set[str] = set()
    for meal in req.meals:
        if meal.meal in seen:
            continue
        seen.add(meal.meal)
        pkg = fnb.packages.get(meal.meal)
        if pkg is None:
            out.notes.append(f"{meal.meal.replace('_', ' ').title()} is not on the menu of packages.")
            continue
        mg = int(meal.guests or guests)
        if meal.meal == "breakfast" and (fnb.breakfast_included_in_rate or
                                         (contract_ok and any(c.breakfast_included for c in matched))):
            out.notes.append("Breakfast is included in the room rate.")
            continue
        if mg < pkg.min_guests:
            out.notes.append(f"{pkg.label} needs at least {pkg.min_guests} guests: left out.")
            continue
        days = max(1, int(meal.days or 1))
        amount = pkg.price_per_person * mg * days
        fnb_total += amount
        why = f"{pkg.label}: {pkg.price_per_person:g} x {mg} guests x {days} day(s) = {amount:g}"
        out.lines.append(Line("fnb", "", pkg.label, mg * days, float(pkg.price_per_person),
                              float(amount), why))
        out.explain.append(why)
    out.fnb_total = fnb_total
    if req.dietary:
        out.notes.append("Noted for the kitchen: " + "; ".join(req.dietary[:4]))

    # taxes and total
    base = rooms_total + fnb_total
    taxes = round_cents(base * money(pricing.tax_pct) / Decimal("100"))
    if taxes:
        out.lines.append(Line("tax", "", f"{pricing.tax_label} ({pricing.tax_pct:g}%)", 1,
                              float(taxes), float(taxes), f"{base:g} x {pricing.tax_pct:g}% = {taxes:g}"))
    out.taxes = taxes
    out.total = base + taxes
    assert_total_invariant(out)

    # terms
    quote_day = date.fromisoformat(req.quote_date) if req.quote_date else date.today()
    arrival = date.fromisoformat(req.arrival)
    release = max(arrival - timedelta(days=params.release_days), quote_day)
    option = min(quote_day + timedelta(days=params.option_days), release)
    deposit = round_cents(out.total * money(terms.deposit_pct) / Decimal("100"))
    out.terms = {
        "deposit_pct": terms.deposit_pct, "deposit_amount": float(deposit),
        "deposit_due_days": terms.deposit_due_days, "release_date": release.isoformat(),
        "attrition_pct": params.attrition_pct,
        "rooms_can_drop": math.floor(peak * params.attrition_pct / 100),
        "option_date": option.isoformat(), "held": False,
    }
    return out


def assert_total_invariant(build: QuoteBuild) -> None:
    """The total is exactly the sum of the lines. A bug here must stop the run."""
    summed = sum((money(x.amount) for x in build.lines), Decimal("0"))
    if round_cents(summed) != round_cents(build.total):
        raise AssertionError(f"quote total {build.total} is not the sum of its lines {summed}")
