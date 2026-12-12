"""Weekly-pool budget: reserve scaling, pool headroom, rollover.

Live users only (snapshot["weekly_pool"]); scenario/benchmark maths
must stay exactly as published, which the legacy assertions pin down.
"""
import sys, os
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.engine import decide, meal_cap_numbers
from app.seed_data import WEEKDAY_HABITS

FRI_LUNCH = datetime(2026, 12, 18, 13, 0)    # Friday
MON_LUNCH = datetime(2026, 12, 14, 13, 0)    # Monday
THU_LUNCH = datetime(2026, 12, 17, 13, 0)    # Thursday


def _snap(now, allowance, spent, days_left):
    return {
        "now": now.isoformat(),
        "user": {"veg": False, "no_deep_fried": False,
                 "high_protein": False, "eating_mins": 15},
        "week": {"weekly_allowance": allowance,
                 "confirmed_spent": spent, "unconfirmed": 0,
                 "days_left": days_left},
        "history": [],
        "mess": {"available": True, "dishes": [
            {"name": "Meals", "veg": True, "fried": False, "heavy": False}]},
        "squad": [], "blind": None, "catalog": [], "pings": {},
        "habits": WEEKDAY_HABITS, "skips": {}, "learned": [],
        "weekly_pool": True,
    }


def test_reserve_scaling_friday_lunch_cap_not_zeroed():
    # Fresh Rs.1000 week: safe_today 142, Friday dinner habit Rs.155.
    legacy = meal_cap_numbers(1000, 7, FRI_LUNCH, "lunch", WEEKDAY_HABITS)
    assert legacy["meal_cap"] == 0            # the old zeroing problem
    pool = meal_cap_numbers(1000, 7, FRI_LUNCH, "lunch", WEEKDAY_HABITS,
                            weekly_pool=True)
    assert pool["habit_reserve"] == 155
    assert pool["reserve"] == 85              # int(142 * 0.6)
    assert pool["meal_cap"] > 0


def test_rollover_saving_grows_later_days():
    mon = decide(_snap(MON_LUNCH, 1000, 0, 7))
    wed = decide(_snap(datetime(2026, 12, 16, 13, 0), 1000, 0, 5))
    assert mon["budget"]["safe_today"] == 142        # 1000 // 7
    assert mon["budget"]["rollover_saved"] == 0      # nothing elapsed yet
    assert wed["budget"]["safe_today"] == 200        # 1000 // 5, rolled fwd
    assert wed["budget"]["safe_today"] > mon["budget"]["safe_today"]
    assert wed["budget"]["rollover_saved"] == 286    # round(1000*2/7) - 0
    assert any("saved Rs.286 earlier this week" in r
               for r in wed["recommendation"]["reasons"])


def test_pool_headroom_rich_week():
    n = meal_cap_numbers(3000, 7, MON_LUNCH, "lunch", WEEKDAY_HABITS,
                         weekly_pool=True)
    base = n["safe_today"] - n["reserve"]
    assert n["meal_cap"] > base
    assert n["meal_cap"] <= int(n["safe_today"] * 1.5)
    assert n["meal_cap"] <= 3000
    # Planned future outs are still covered after spending the cap.
    assert 3000 - n["meal_cap"] >= n["planned_future"]


def test_poor_week_unchanged_cap_floors_mess_wins():
    d = decide(_snap(THU_LUNCH, 300, 300, 4))   # nothing left
    assert d["budget"]["money_left"] == 0
    assert d["budget"]["meal_cap"] == 0
    assert d["budget"]["shortfall"] is True     # raw reserve stands
    assert d["recommendation"]["type"] == "mess"
    # Nearly-empty pool never goes negative or below the base cap.
    n = meal_cap_numbers(50, 4, THU_LUNCH, "lunch", WEEKDAY_HABITS,
                         weekly_pool=True)
    assert 0 <= n["meal_cap"] <= 50


def test_scenario_maths_unchanged_without_pool_flag():
    # Monday scenario numbers as published: safe 107, reserve 100, cap 7.
    n = meal_cap_numbers(750, 7, datetime(2026, 12, 14, 8, 20),
                         "breakfast", WEEKDAY_HABITS)
    assert (n["safe_today"], n["reserve"], n["meal_cap"]) == (107, 100, 7)
    assert n["pool_cap"] is None
