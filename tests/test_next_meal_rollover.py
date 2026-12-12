"""Next-meal rollover: after dinner closes (22:00 IST) the decision
is TOMORROW's breakfast — date, weekday, mess menu, week maths and
ranking cache all roll forward. Regression for Kishan's screenshot
Sat 12 Dec 2026 22:51: heading said "Saturday breakfast" with
Saturday idli; the next meal was Sunday breakfast (bread + jam).

Dates: Sat 2026-12-12, Sun 13, Mon 14 (anchor Monday). The week
containing Sat 12 runs Mon 7 - Sun 13, so Sunday is its last day.
"""
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

DB = "/tmp/test_messmind_rollover.db"
if os.path.exists(DB):
    os.remove(DB)
os.environ["DATABASE_URL"] = f"sqlite:///{DB}"

from app import ranking, store  # noqa: E402
store._engine = None
store._Session = None

from app.engine import decide, resolve_meal_slot  # noqa: E402

SAT = datetime(2026, 12, 12)
SUN = datetime(2026, 12, 13)
MON = datetime(2026, 12, 14)


def _at(day, hh, mm=0):
    return day.replace(hour=hh, minute=mm)


# ---------------------------------------------------------------- slots
def test_slot_boundaries():
    cases = [
        # (now, meal, is_next, meal_date)
        (_at(SAT, 21, 59), "dinner", False, "2026-12-12"),
        (_at(SAT, 22, 0), "breakfast", True, "2026-12-13"),
        (_at(SAT, 22, 51), "breakfast", True, "2026-12-13"),
        (_at(SAT, 23, 59), "breakfast", True, "2026-12-13"),
        (_at(SUN, 0, 30), "breakfast", True, "2026-12-13"),
        (_at(SUN, 6, 0), "breakfast", False, "2026-12-13"),
        (_at(SAT, 10, 30), "lunch", True, "2026-12-12"),
        (_at(SAT, 10, 45), "lunch", True, "2026-12-12"),
        (_at(SAT, 15, 30), "dinner", True, "2026-12-12"),
        (_at(SAT, 16, 0), "dinner", True, "2026-12-12"),
        (_at(SAT, 17, 30), "dinner", False, "2026-12-12"),
        (_at(SUN, 22, 30), "breakfast", True, "2026-12-14"),
        (_at(MON, 0, 30), "breakfast", True, "2026-12-14"),
    ]
    for now, meal, is_next, meal_date in cases:
        got_meal, got_next, meal_dt = resolve_meal_slot(now)
        assert (got_meal, got_next) == (meal, is_next), now
        assert meal_dt.date().isoformat() == meal_date, now


# ---------------------------------------------------------------- DB path
def _user_with_saturday_spend():
    db = store.session()
    user = store.get_or_create_user(db, "rollover-test")
    user.weekly_allowance = 1000
    user.week_start = "2026-12-14"  # Monday anchor
    db.query(store.MealEvent).filter_by(user_id=user.id).delete()
    db.add(store.MealEvent(
        user_id=user.id, ts="2026-12-12T13:00:00", meal="lunch",
        shop_id="cafe_cusat", dish_id="x", dish_name="Meals",
        cost=341, heavy=False, status="confirmed"))
    db.commit()
    return db, user


def _decide_at(db, user, now):
    snap = store.build_snapshot(db, user, now)
    return snap, decide(snap)


def _all_dishes(decision):
    opts = ([decision["recommendation"]] if decision["recommendation"]
            else []) + decision["alternatives"]
    return [o["dish"] for o in opts]


def test_saturday_night_decides_sunday_breakfast():
    db, user = _user_with_saturday_spend()
    try:
        snap, d = _decide_at(db, user, _at(SAT, 22, 51))
        assert d["meal"] == "breakfast"
        assert d["is_next_meal"] is True
        assert d["at"].startswith("2026-12-12T22:51")
        assert d["meal_date"] == "2026-12-13"
        assert d["meal_weekday"] == "Sunday"
        assert d["meal_at"].startswith("2026-12-13T08:15")
        # Sunday Sagar breakfast, not Saturday idli.
        assert snap["mess"]["dishes"][0]["name"].startswith("Bread + jam")
        assert any("Bread + jam" in dish for dish in _all_dishes(d))
        mess_opts = [o for o in ([d["recommendation"]] if d["recommendation"]
                                 else []) + d["alternatives"]
                     if o["type"] == "mess"]
        assert mess_opts and "Bread + jam" in mess_opts[0]["dish"]
        # Week maths: Sunday is the last day of the Mon-Sun week,
        # money unchanged by the rollover.
        assert d["budget"]["days_left"] == 1
        assert d["budget"]["money_left"] == 659
        assert d["budget"]["safe_today"] == 659
    finally:
        db.close()


def test_saturday_dinner_still_saturday():
    db, user = _user_with_saturday_spend()
    try:
        snap, d = _decide_at(db, user, _at(SAT, 21, 59))
        assert d["meal"] == "dinner"
        assert d["is_next_meal"] is False
        assert d["meal_date"] == "2026-12-12"
        assert d["meal_weekday"] == "Saturday"
        assert "Chapati" in snap["mess"]["dishes"][0]["name"]
        assert d["budget"]["days_left"] == 2
        assert d["budget"]["money_left"] == 659
    finally:
        db.close()


def test_sunday_early_morning_same_sunday_breakfast():
    db, user = _user_with_saturday_spend()
    try:
        _, d = _decide_at(db, user, _at(SUN, 0, 30))
        assert d["meal"] == "breakfast"
        assert d["is_next_meal"] is True
        assert d["meal_date"] == "2026-12-13"
        assert d["meal_weekday"] == "Sunday"
        assert d["budget"]["days_left"] == 1
        assert d["budget"]["money_left"] == 659
    finally:
        db.close()


def test_sunday_night_rolls_into_fresh_monday_week():
    db, user = _user_with_saturday_spend()
    try:
        snap, d = _decide_at(db, user, _at(SUN, 22, 30))
        assert d["meal"] == "breakfast"
        assert d["meal_date"] == "2026-12-14"
        assert d["meal_weekday"] == "Monday"
        assert "Uppumavu" in snap["mess"]["dishes"][0]["name"]
        # New anchor cycle: full week, prior spend excluded.
        assert d["budget"]["days_left"] == 7
        assert d["budget"]["money_left"] == 1000
    finally:
        db.close()


def test_monday_early_morning_new_week_same_day_breakfast():
    db, user = _user_with_saturday_spend()
    try:
        snap, d = _decide_at(db, user, _at(MON, 0, 30))
        assert d["meal"] == "breakfast"
        assert d["is_next_meal"] is True
        assert d["meal_date"] == "2026-12-14"
        assert "Uppumavu" in snap["mess"]["dishes"][0]["name"]
        assert d["budget"]["days_left"] == 7
        assert d["budget"]["money_left"] == 1000
    finally:
        db.close()


def test_daytime_gaps_stay_same_day():
    db, user = _user_with_saturday_spend()
    try:
        snap, d = _decide_at(db, user, _at(SAT, 10, 45))
        assert (d["meal"], d["is_next_meal"], d["meal_date"]) == \
            ("lunch", True, "2026-12-12")
        assert "Sadhya" in snap["mess"]["dishes"][0]["name"] or \
            "sadhya" in snap["mess"]["dishes"][0]["name"].lower()

        snap, d = _decide_at(db, user, _at(SAT, 16, 0))
        assert (d["meal"], d["is_next_meal"], d["meal_date"]) == \
            ("dinner", True, "2026-12-12")
        assert "Chapati" in snap["mess"]["dishes"][0]["name"]
        # Next-meal shop hours judged at the meal's representative
        # time, not 16:00: dinner shops are candidates, not all
        # blocked as closed.
        opts = ([d["recommendation"]] if d["recommendation"]
                else []) + d["alternatives"]
        assert any(o["type"] == "outside" for o in opts)
    finally:
        db.close()


# ---------------------------------------------------------------- cache
def test_ranking_cache_separates_rolled_meal_date():
    cand = [{"dish_id": "mess_breakfast", "landed_cost": 0,
             "shop_id": "mess"}]
    ctx = {"weekday": "sunday", "meal": "breakfast"}
    sat_night = {"at": "2026-12-12T22:51:00", "meal": "breakfast",
                 "meal_date": "2026-12-13"}
    sun_morning = {"at": "2026-12-13T07:00:00", "meal": "breakfast",
                   "meal_date": "2026-12-13"}
    sat_dinner = {"at": "2026-12-12T21:00:00", "meal": "dinner",
                  "meal_date": "2026-12-12"}
    # Same Sunday breakfast decided Sat night or Sun morning: one key.
    assert ranking.cache_key("u", sat_night, ctx, cand) == \
        ranking.cache_key("u", sun_morning, ctx, cand)
    # Saturday dinner never serves Sunday breakfast.
    assert ranking.cache_key("u", sat_dinner, ctx, cand) != \
        ranking.cache_key("u", sat_night, ctx, cand)


def test_ranking_context_weekday_is_meal_weekday():
    db, user = _user_with_saturday_spend()
    try:
        snap, d = _decide_at(db, user, _at(SAT, 22, 51))
        d["_candidate_pool"] = []
        ctx = ranking.build_ranking_context(d, snap)
        assert ctx["weekday"] == "sunday"
        assert ctx["meal_date"] == "2026-12-13"
        assert ctx["meal"] == "breakfast"
    finally:
        db.close()
