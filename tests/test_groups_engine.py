"""The group quote rules (tools/group_engine.py): pure functions, no model, no files."""

from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools.group_engine import (Contract, Fnb, FnbPackage, Meal, Night, Params, Pricing, Request,
                                Terms, allocate, assert_total_invariant, build_quote, money,
                                round_units)

D = Decimal


def pricing(**kw) -> Pricing:
    base = dict(size_bands=[{"min_rooms": 5, "max_rooms": 9, "discount": 0.10},
                            {"min_rooms": 10, "max_rooms": 19, "discount": 0.12},
                            {"min_rooms": 20, "max_rooms": 40, "discount": 0.15}],
                season_overrides=[], floors={"double": 180, "single": 150}, default_floor=150,
                tax_pct=10.0, tax_label="Taxes")
    base.update(kw)
    return Pricing(**base)


def fnb() -> Fnb:
    return Fnb(packages={
        "breakfast": FnbPackage("breakfast", "Breakfast", D("24"), 10),
        "dinner": FnbPackage("dinner", "Dinner", D("72"), 15)})


def inventory(days, bar=239, available=40, rt="double", **over) -> list[Night]:
    return [Night(d, rt, D(str(over.get(d, {}).get("price", bar))),
                  over.get(d, {}).get("available", available), over.get(d, {}).get("closed", False))
            for d in days]


NIGHTS = ["2027-05-13", "2027-05-14", "2027-05-15"]


def quote(req: Request, inv=None, contracts=None, pr=None, params=None, fb=None):
    return build_quote(req, params or Params(), pr or pricing(), fb or fnb(), Terms(25, 14),
                       contracts or [], inv if inv is not None else inventory(NIGHTS), "USD",
                       {"double": "Double"})


def req(**kw) -> Request:
    base = dict(arrival="2027-05-13", departure="2027-05-16", rooms=12, guests=24,
                quote_date="2027-03-02", sender_email="a@example.com")
    base.update(kw)
    return Request(**base)


def test_size_band_discount_and_logged_formula():
    q = quote(req())
    assert q.action == "quote" and q.peak_rooms == 12
    room = q.lines[0]
    assert room.unit_price == 210            # 239 x 0.88 = 210.32 -> 210
    assert "BAR 239 x 0.88 = 210.32 -> 210" in room.explain
    assert "(floor 180)" in room.explain


def test_season_override_replaces_the_size_band():
    pr = pricing(season_overrides=[{"label": "Holiday", "from": "2027-05-15", "to": "2027-05-31", "discount": 0}])
    q = quote(req(), pr=pr)
    prices = {x.date: x.unit_price for x in q.lines if x.kind == "room"}
    assert prices["2027-05-14"] == 210 and prices["2027-05-15"] == 239
    assert "season override Holiday" in q.explain[2]


def test_floor_lifts_a_low_group_rate_and_logs_it():
    q = quote(req(), inv=inventory(NIGHTS, bar=190))          # 190 x 0.88 = 167 < floor 180
    assert all(x.unit_price == 180 for x in q.lines if x.kind == "room")
    assert "lifted to floor 180" in q.explain[0]


def test_rounding_is_half_up_not_bankers():
    assert round_units(D("210.5")) == 211 and round_units(D("211.5")) == 212


def test_contract_rate_inside_its_dates_wins_and_breakfast_is_included():
    c = [Contract("Acme", "acme.example.com", "double", D("179"), "2027-01-01", "2027-12-31", True)]
    q = quote(req(sender_email="x@acme.example.com", meals=[Meal("breakfast", 3)]), contracts=c)
    assert {x.unit_price for x in q.lines if x.kind == "room"} == {179}
    assert q.contract_id == "Acme" and not q.flags
    assert not [x for x in q.lines if x.kind == "fnb"]
    assert any("Breakfast is included" in n for n in q.notes)


def test_contract_outside_its_dates_uses_group_rate_and_asks_a_person():
    c = [Contract("Acme", "acme.example.com", "double", D("179"), "2027-06-01", "2027-12-31")]
    q = quote(req(sender_email="x@acme.example.com"), contracts=c)
    assert {x.unit_price for x in q.lines if x.kind == "room"} == {210}
    assert [f.code for f in q.flags] == ["contract_dates"]


def test_other_room_types_get_the_group_rate_when_the_contract_covers_one():
    c = [Contract("Acme", "acme.example.com", "double", D("179"), "2027-01-01", "2027-12-31")]
    inv = inventory(NIGHTS) + inventory(NIGHTS, bar=209, rt="single")
    q = quote(req(rooms=10, room_mix={"double": 6, "single": 4}, sender_email="x@acme.example.com"),
              inv=inv, contracts=c)
    by = {x.label: x.unit_price for x in q.lines if x.kind == "room"}
    assert by["Double"] == 179 and by["Single"] == 184   # 209 x 0.88 = 183.92 -> 184


def test_displacement_share_flags_the_worst_night():
    inv = inventory(NIGHTS, available=30, **{"2027-05-14": {"available": 33}})
    q = quote(req(rooms=12), inv=inv)           # 12 / 30 = 40% > 30%
    assert [f.code for f in q.flags] == ["displacement"]
    assert "group takes 40% of what is left on 13 May" in q.flags[0].text


def test_type_with_too_few_rooms_fails_for_that_night_only():
    inv = inventory(NIGHTS, **{"2027-05-14": {"available": 8}})
    q = quote(req(rooms=12), inv=inv)
    assert [f.code for f in q.flags if f.code == "no_availability"]
    assert len([x for x in q.lines if x.kind == "room"]) == 2
    assert q.unavailable and "14 May" in q.unavailable[0]


def test_missing_rate_in_a_season_crossing_stay_is_named():
    pr = pricing(season_overrides=[{"label": "Holiday", "from": "2027-05-15", "to": "2027-05-31", "discount": 0}])
    q = quote(req(), inv=inventory(NIGHTS[:2]), pr=pr)
    flag = next(f for f in q.flags if f.code == "no_rate")
    assert "no rate for Double on 15 May" in flag.text and "Holiday boundary" in flag.text


def test_meal_below_min_guests_is_left_out_with_a_note():
    q = quote(req(rooms=5, guests=8, meals=[Meal("breakfast", 3), Meal("dinner", 1)]))
    assert not [x for x in q.lines if x.kind == "fnb"]
    assert sum("needs at least" in n for n in q.notes) == 2


def test_fnb_line_is_price_times_guests_times_days():
    q = quote(req(meals=[Meal("breakfast", 3), Meal("dinner", 1)]))
    meals = {x.label: x.amount for x in q.lines if x.kind == "fnb"}
    assert meals == {"Breakfast": 24 * 24 * 3, "Dinner": 72 * 24}


def test_total_equals_the_sum_of_the_lines():
    q = quote(req(meals=[Meal("breakfast", 3), Meal("dinner", 1)]))
    assert sum(money(x.amount) for x in q.lines) == q.total
    assert q.taxes == (q.rooms_total + q.fnb_total) * D("0.10")
    q.total += D("1")
    with pytest.raises(AssertionError):
        assert_total_invariant(q)


def test_size_rules_return_or_flag():
    small = quote(req(rooms=3, guests=6))
    assert small.action == "return_to_router" and small.action_reason == "under 5 rooms: enquiry desk"
    big = quote(req(rooms=45, guests=90), inv=inventory(NIGHTS, available=200))
    assert big.action == "quote" and big.flags[0].code == "size"


def test_terms_dates_and_attrition():
    q = quote(req())
    assert q.terms["release_date"] == "2027-04-22"      # arrival - 21 days
    assert q.terms["option_date"] == "2027-03-09"       # quote date + 7 days
    assert q.terms["rooms_can_drop"] == 1               # 10% of 12
    assert q.terms["deposit_amount"] == float(q.total * D("0.25"))


def test_allocate_uses_largest_remainder():
    assert allocate(15, {"double": 8, "twin": 4}, "double") == {"double": 10, "twin": 5}
    assert allocate(7, {}, "double") == {"double": 7}
