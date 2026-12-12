"""Acceptance tests for the MessMind engine — the behaviours the pitch
promises. The engine is pure, so these run without HTTP or a database.
"""
import sys, os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import benchmark as bench
from app.engine import decide, resolve_meal
from app.seed_data import EATERIES, MESS_TIMETABLE, SCENARIOS, WEEKDAY_HABITS


def _snap_from_scenario(name):
    scen = SCENARIOS[name]
    from datetime import date
    now = scen["now"]
    from datetime import datetime
    dt = datetime.fromisoformat(now)
    week_start = date.fromisoformat(scen["week_start"])
    days_left = max(1, 7 - (dt.date() - week_start).days)
    meal, _ = resolve_meal(dt)
    return {
        "now": now,
        "user": {"weekly_allowance": scen["weekly_allowance"], "veg": False,
                 "no_deep_fried": False, "high_protein": False,
                 "next_class_at": scen.get("next_class_at"), "eating_mins": 15},
        "week": {"weekly_allowance": scen["weekly_allowance"],
                 "confirmed_spent": scen["confirmed_spent"],
                 "unconfirmed": sum(c["amount"] for c in scen.get("pending_commits", [])),
                 "days_left": days_left},
        "history": scen.get("history", []),
        "mess": {"available": True,
                 "dishes": MESS_TIMETABLE[dt.weekday()][meal]},
        "squad": scen.get("squad", []),
        "blind": None,
        "catalog": EATERIES,
        "pings": scen.get("pings", {}),
        "habits": WEEKDAY_HABITS,
        "skips": {},
    }


def test_monday_fresh_mess_first_and_cap_107():
    d = decide(_snap_from_scenario("monday"))
    assert d["meal"] == "breakfast"  # real menu: Mon lunch egg burji is veg-vetoed
    assert d["budget"]["safe_today"] == 107  # 750 // 7
    assert d["recommendation"]["type"] == "mess"
    assert d["budget"]["meal_cap"] == 7  # 107 - 100 Monday dinner reserve (Souq biriyani)
    assert d["moments"]["unverified"] is True  # canteen ping 64m old


def test_thursday_tight_mess_wins_biriyani_blocked():
    d = decide(_snap_from_scenario("thursday"))
    assert d["budget"]["money_left"] == 190
    assert d["budget"]["unconfirmed"] == 100  # CUSAT Restaurant chicken biriyani pending
    assert d["budget"]["safe_today"] == 47  # 190 // 4
    assert d["budget"]["shortfall"] is True  # 100 dinner habit > 47
    assert d["budget"]["meal_cap"] == 0
    assert d["cooldown"]["active"] is True
    assert d["recommendation"]["type"] == "mess"
    blocked = {(b.get("shop_id"), b.get("dish")) for b in d["blocked"]}
    assert ("pallath", "Beef Biryani") in blocked  # heavy, cooldown blocks it
    assert d["moments"]["cooldown"] is True
    assert d["moments"]["budget_confidence"] is True


def test_rush_slow_shops_are_tight_not_late():
    d = decide(_snap_from_scenario("rush"))
    assert d["budget"]["safe_today"] == 84  # (750-330) // 5
    assert d["moments"]["class_break"] is True
    tight = [c for c in d["alternatives"] + ([d["recommendation"]] if d["recommendation"] else [])
             if c.get("tight")]
    assert tight, "someone should be flagged Tight in the rush state"
    # 25 mins to class: only the campus canteen fits (3 walk + 6 prep
    # + 15 eating = 24, tight with 1 min spare) and headlines over
    # mess; mess is the Rs.0 fallback. Sree Aryaas, the old rush pick,
    # is permanently closed and out of the catalog.
    assert d["recommendation"]["shop_id"] == "cusat_restaurant"
    assert d["recommendation"]["tight"] is True
    assert any(a["type"] == "mess" for a in d["alternatives"])


def test_skip_twice_mutes_and_third_hides():
    snap = _snap_from_scenario("monday")
    snap["skips"] = {"pallath": {"count": 2, "muted_until": "2026-12-24",
                                      "hidden": False, "last_reason": "too_far"}}
    d = decide(snap)
    assert any(m["shop_id"] == "pallath" for m in d["muted"])
    assert not any((c.get("shop_id") == "pallath") for c in d["alternatives"])
    snap["skips"] = {"pallath": {"count": 3, "muted_until": None,
                                      "hidden": True, "last_reason": "too_costly"}}
    d = decide(snap)
    assert any(b.get("shop_id") == "pallath" and "hidden" in (b.get("why") or "")
               for b in d["blocked"])


def test_blind_session_cap_wins():
    snap = _snap_from_scenario("monday")
    snap["blind"] = {"active": True, "anon_min_cap": 45,
                     "anon_veg": False, "anon_no_deep_fried": False}
    d = decide(snap)
    assert d["group"]["cap"] == 7  # meal cap 7 < blind 45, budget still tightest
    assert d["group"]["blind"] is True


def test_blind_cap_below_meal_cap():
    snap = _snap_from_scenario("monday")
    snap["week"] = {"weekly_allowance": 1500, "confirmed_spent": 0,
                    "unconfirmed": 0, "days_left": 7}
    snap["blind"] = {"active": True, "anon_min_cap": 45,
                     "anon_veg": False, "anon_no_deep_fried": False}
    d = decide(snap)
    assert d["group"]["cap"] == 45
    assert d["group"]["tightest"] == "blind session (anonymous)"


def test_stale_ping_is_unverified_not_open():
    snap = _snap_from_scenario("monday")
    # raise the allowance so the canteen is an affordable candidate, not cap-blocked
    snap["week"] = {"weekly_allowance": 1500, "confirmed_spent": 0,
                    "unconfirmed": 0, "days_left": 7}
    d = decide(snap)
    canteen = [c for c in d["alternatives"] if c["shop_id"] == "cusat_restaurant"]
    assert canteen and canteen[0]["unverified"] is True


def test_benchmark_runs_40_cases():
    result = bench.run(live_llm=False)
    assert result["total_cases"] == 40
    assert result["naive_chatbot"]["status"].startswith("pending")
    assert result["engine"]["failures"] == 0
