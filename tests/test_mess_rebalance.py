"""Mess-vs-outside scoring rebalance (12 Dec 2026).

Mess used to score an unbeatable 100, so it was the highlighted pick
at every meal until the user skipped it enough to train learning.
Now mess is a strong-but-beatable baseline (65 + bonuses) and outside
dishes score on price-vs-cap, walk, variety and learned signals.
"""
import sys, os
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.engine import decide
from app.seed_data import EATERIES, MESS_TIMETABLE, WEEKDAY_HABITS


def _snap(now, allowance=1000, spent=0, days_left=7, history=None,
          mess_dishes=None, catalog=None, learned=None, weekly_pool=True):
    dt = datetime.fromisoformat(now)
    from app.engine import resolve_meal
    meal, _ = resolve_meal(dt)
    if mess_dishes is None:
        mess_dishes = MESS_TIMETABLE[dt.weekday()][meal]
    return {
        "now": now,
        "user": {"veg": False, "no_deep_fried": False,
                 "high_protein": False, "eating_mins": 15},
        "week": {"weekly_allowance": allowance,
                 "confirmed_spent": spent, "unconfirmed": 0,
                 "days_left": days_left},
        "history": history or [],
        "mess": {"available": bool(mess_dishes), "dishes": mess_dishes},
        "squad": [], "blind": None,
        "catalog": EATERIES if catalog is None else catalog,
        "pings": {}, "habits": WEEKDAY_HABITS, "skips": {},
        "learned": learned or [], "weekly_pool": weekly_pool,
    }


def _mess_option(d):
    options = ([d["recommendation"]] if d["recommendation"] else []) \
        + d["alternatives"]
    return next((o for o in options if o["type"] == "mess"), None)


def test_healthy_pool_outside_headlines_mess_is_fallback():
    # Wednesday lunch, fresh Rs.1000 week (5 days left, nothing spent):
    # plain mess meals no longer auto-win.
    d = decide(_snap("2026-12-16T13:00:00", days_left=5))
    rec = d["recommendation"]
    assert rec["type"] == "outside"
    assert rec["landed_cost"] <= 0.7 * d["group"]["cap"]
    # Reasons are capped at 3 by importance (price, warnings,
    # rollover/budget) — the budget line survives, filler drops.
    assert len(rec["reasons"]) <= 3
    assert any("budget is bigger" in r or "Fits comfortably" in r
               for r in rec["reasons"])
    mess = _mess_option(d)
    assert mess is not None and mess["score"] == 65.0
    assert any("still there at Rs.0" in r for r in mess["reasons"])


def test_tight_budget_mess_wins():
    # Rs.100 left for 5 days: cap Rs.20, cheapest outside is 85% of cap
    # so its price points collapse and mess wins without a special case.
    d = decide(_snap("2026-12-16T13:00:00", spent=900, days_left=5))
    assert d["budget"]["meal_cap"] == 20
    assert d["recommendation"]["type"] == "mess"
    assert any("Money is tight" in r
               for r in d["recommendation"]["reasons"])


def test_cooldown_only_heavy_outside_mess_wins():
    heavy_shop = [{
        "id": "biriyani_place", "name": "Biriyani Place", "walk_mins": 5,
        "auto_mins": None, "prep_mins": 10, "open": {"lunch": [660, 930]},
        "menu": {"lunch": [{"dish_id": "bp_biriyani", "name": "Chicken Biriyani",
                            "price": 100, "veg": False, "fried": False,
                            "heavy": True, "protein": True}]},
    }]
    history = [
        {"date": "2026-12-14", "meal": "lunch", "heavy": True,
         "cost": 200, "shop_id": "pallath"},
        {"date": "2026-12-15", "meal": "dinner", "heavy": True,
         "cost": 290, "shop_id": "thalappakatti"},
    ]
    d = decide(_snap("2026-12-16T13:00:00", days_left=5,
                     history=history, catalog=heavy_shop))
    assert d["cooldown"]["active"] is True
    assert d["recommendation"]["type"] == "mess"
    assert any(b["shop_id"] == "biriyani_place" for b in d["blocked"])


def test_variety_bonus_flips_close_call():
    # Cap Rs.45 (legacy maths): best outside scores 62.9 vs mess 65.
    base = _snap("2026-12-16T13:00:00", allowance=315, weekly_pool=False)
    d = decide(base)
    assert d["budget"]["meal_cap"] == 45
    assert d["recommendation"]["type"] == "mess"

    # Two mess meals in a row -> +8 variety flips it outside.
    streak = [
        {"date": "2026-12-15", "meal": "lunch", "heavy": False,
         "cost": 0, "shop_id": "mess", "dish": "Meals + parippu curry"},
        {"date": "2026-12-15", "meal": "dinner", "heavy": False,
         "cost": 0, "shop_id": "mess", "dish": "Appam + green peas"},
    ]
    d = decide(_snap("2026-12-16T13:00:00", allowance=315,
                     weekly_pool=False, history=streak))
    assert d["recommendation"]["type"] == "outside"
    assert any("change from mess" in r
               for r in d["recommendation"]["reasons"])

    # Same mess dish as yesterday's lunch also earns the bonus, even
    # with only a one-meal mess streak.
    repeat = [
        {"date": "2026-12-15", "meal": "lunch", "heavy": False,
         "cost": 0, "shop_id": "mess",
         "dish": MESS_TIMETABLE[2]["lunch"][0]["name"]},
    ]
    d = decide(_snap("2026-12-16T13:00:00", allowance=315,
                     weekly_pool=False, history=repeat))
    assert d["recommendation"]["type"] == "outside"


def test_special_mess_dish_competitive_at_moderate_cap():
    # Monday dinner chicken biriyani at cap Rs.45: special bonus lifts
    # mess to 71 and it beats the best outside (Rs.33 canteen combo,
    # ~67.7 with verified Maps prices). The same cap with a plain
    # mess dish headlines outside instead.
    d = decide(_snap("2026-12-14T20:00:00", allowance=315,
                     weekly_pool=False))
    assert d["budget"]["meal_cap"] == 45
    assert d["recommendation"]["type"] == "mess"
    assert d["recommendation"]["dish"] == "Chicken biriyani"
    assert d["recommendation"]["score"] == 71.0
    assert any("better meals" in r for r in d["recommendation"]["reasons"])

    plain = [{"name": "Kanji + payar", "veg": True,
              "fried": False, "heavy": False}]
    d = decide(_snap("2026-12-14T20:00:00", allowance=315,
                     weekly_pool=False, mess_dishes=plain))
    assert d["recommendation"]["type"] == "outside"
    assert _mess_option(d)["score"] == 65.0


def test_ate_out_last_meal_boosts_mess():
    history = [{"date": "2026-12-15", "meal": "dinner", "heavy": False,
                "cost": 155, "shop_id": "al_taza"}]
    d = decide(_snap("2026-12-16T13:00:00", allowance=315,
                     weekly_pool=False, history=history))
    assert d["recommendation"]["type"] == "mess"
    assert d["recommendation"]["score"] == 70.0  # 65 + 5 after-out bonus
    assert any("ate out last meal" in r
               for r in d["recommendation"]["reasons"])


def test_skip_learning_still_flips_mess():
    # Learned avoids_mess (from repeated mess skips) pulls mess from
    # 65 to 50 (learned adjustment clamped at -15) and outside wins
    # even at the tight-ish cap where mess otherwise headlines.
    pattern = {"kind": "avoids_mess", "weekday": None, "meal": None,
               "scope_label": "overall", "strength": 1.0, "evidence": 6,
               "shop_id": None,
               "note": "Learned: you usually skip the mess."}
    d = decide(_snap("2026-12-16T13:00:00", allowance=315,
                     weekly_pool=False, learned=[pattern]))
    assert d["recommendation"]["type"] == "outside"
    assert _mess_option(d)["score"] == 50.0
