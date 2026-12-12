"""Calendar-picker time handling: `at` parsing and week bounds.

Regression for Kishan's screenshot (12 Dec 2026): picking Sun 13 Dec
2:50 pm showed "Sunday breakfast" because the frontend sends UTC ISO
(09:20Z) and the backend read that wall time as IST. Also "₹1000 for
8 days": a future week_start anchor made days_left 8.
"""
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

DB = "/tmp/test_messmind_time.db"
if os.path.exists(DB):
    os.remove(DB)
os.environ["DATABASE_URL"] = f"sqlite:///{DB}"

from app import store  # noqa: E402
store._engine = None
store._Session = None

from fastapi.testclient import TestClient  # noqa: E402
from app.engine import resolve_meal  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)


def test_parse_at_all_forms_same_ist():
    # Sun 13 Dec 2026, 2:50 pm IST in three spellings.
    expected = datetime(2026, 12, 13, 14, 50)
    assert store.parse_at("2026-12-13T09:20:00Z") == expected
    assert store.parse_at("2026-12-13T14:50:00+05:30") == expected
    assert store.parse_at("2026-12-13T14:50:00") == expected
    assert resolve_meal(expected)[0] == "lunch"


def test_today_endpoint_z_form_is_lunch_not_breakfast():
    for at in ("2026-12-13T09:20:00Z",
               "2026-12-13T14:50:00+05:30",
               "2026-12-13T14:50:00"):
        r = client.get("/api/today", params={"at": at})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["meal"] == "lunch", (at, body["meal"])
        assert body["at"].startswith("2026-12-13T14:50")


def test_meal_boundaries_via_z_form():
    # IST boundaries: breakfast 06:00, lunch 11:00, dinner 17:30.
    cases = [
        ("2026-12-14T00:30:00Z", "breakfast"),   # 06:00 IST
        ("2026-12-14T04:59:00Z", "breakfast"),   # 10:29 IST
        ("2026-12-14T05:30:00Z", "lunch"),       # 11:00 IST
        ("2026-12-14T10:00:00Z", "lunch"),       # 15:30 IST, next=dinner?
        ("2026-12-14T12:00:00Z", "dinner"),      # 17:30 IST
        ("2026-12-14T16:29:00Z", "dinner"),      # 21:59 IST
    ]
    for at, meal in cases:
        parsed = store.parse_at(at)
        got, _ = resolve_meal(parsed)
        if at.endswith("10:00:00Z"):
            # 15:30 is lunch window close (exclusive): next meal dinner.
            assert got == "dinner", (at, got)
        else:
            assert got == meal, (at, got)


def test_days_left_clamped_and_week_aligned():
    db = store.session()
    try:
        user = store.get_or_create_user(db, "demo")
        user.week_start = "2026-12-14"  # Monday anchor (column default)
        db.commit()
        # Day before the anchor: prior cycle, last day — never 8.
        start, days_left = store._week_bounds(user, datetime(2026, 12, 13, 14, 50))
        assert days_left == 1
        assert start.isoformat() == "2026-12-07"
        # Anchor day itself: fresh week.
        start, days_left = store._week_bounds(user, datetime(2026, 12, 14, 9, 0))
        assert (start.isoformat(), days_left) == ("2026-12-14", 7)
        # Next week pick: that week's cycle.
        start, days_left = store._week_bounds(user, datetime(2026, 12, 23, 13, 0))
        assert (start.isoformat(), days_left) == ("2026-12-21", 5)
        # Far future / past stay within 1..7.
        for dt in (datetime(2027, 6, 1, 12, 0), datetime(2025, 1, 1, 12, 0)):
            _, days_left = store._week_bounds(user, dt)
            assert 1 <= days_left <= 7
    finally:
        db.close()


def test_today_future_pick_days_left_within_week():
    r = client.get("/api/today", params={"at": "2026-12-13T09:20:00Z"})
    assert r.status_code == 200, r.text
    assert 1 <= r.json()["budget"]["days_left"] <= 7
