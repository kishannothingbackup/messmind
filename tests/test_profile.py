"""HTTP + store tests for the profile page backend.

Covers GET/PUT /api/profile, PUT /api/profile/mess-menu, the custom
mess dish flowing into the engine snapshot, and the chat
set_mess_menu intent (model stubbed, same pattern as test_chat.py).
Each test registers its own user so shared demo state cannot leak in.
Runs against a throwaway SQLite file.
"""
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

DB = "/tmp/test_messmind_profile.db"
if os.path.exists(DB):
    os.remove(DB)
os.environ["DATABASE_URL"] = f"sqlite:///{DB}"

from app import llm, seed_data, store  # noqa: E402
store._engine = None
store._Session = None

from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)
_counter = [0]


def _fresh_headers():
    _counter[0] += 1
    r = client.post("/api/auth/register",
                    json={"username": f"profile{_counter[0]}",
                          "password": "secret123",
                          "name": "Profile Tester"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_get_profile_defaults_seed_prefilled():
    h = _fresh_headers()
    r = client.get("/api/profile", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "Profile Tester"
    assert body["weekly_allowance"] == 1000
    assert body["veg"] is False
    assert body["mess_menu_custom"] is False
    menu = body["mess_menu"]
    assert sorted(menu.keys()) == [str(i) for i in range(7)]
    # Prefilled from the seed timetable (real Sagar menu, 12 Dec 2026).
    assert menu["0"]["lunch"] == \
        seed_data.MESS_TIMETABLE[0]["lunch"][0]["name"]
    assert menu["6"]["dinner"] == "Kanji + payar + chammanthi"


def test_get_profile_demo_without_token():
    r = client.get("/api/profile")
    assert r.status_code == 200, r.text
    assert sorted(r.json()["mess_menu"].keys()) == [str(i) for i in range(7)]


def test_put_profile_budget_and_prefs():
    h = _fresh_headers()
    r = client.put("/api/profile", headers=h, json={
        "weekly_allowance": 1200, "veg": True, "no_deep_fried": True,
        "high_protein": True, "heavy_frequency": "rarely", "name": "Kishan R"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["weekly_allowance"] == 1200
    assert body["veg"] is True and body["no_deep_fried"] is True
    assert body["high_protein"] is True
    assert body["heavy_frequency"] == "rarely"
    assert body["name"] == "Kishan R"
    # Partial update leaves the rest alone.
    r = client.put("/api/profile", headers=h, json={"veg": False})
    assert r.json()["veg"] is False
    assert r.json()["weekly_allowance"] == 1200


def test_put_profile_rejects_absurd_allowance():
    h = _fresh_headers()
    for bad in (0, -500, 100001):
        r = client.put("/api/profile", headers=h,
                       json={"weekly_allowance": bad})
        assert r.status_code == 422, (bad, r.text)


def test_put_mess_menu_then_get_shows_custom():
    h = _fresh_headers()
    r = client.put("/api/profile/mess-menu", headers=h, json={"mess_menu": {
        "0": {"dinner": "  Egg Curry + Chapati  "},
        "4": {"lunch": "Chicken Biryani"},
        "9": {"lunch": "Unknown Day"},          # ignored
        "1": {"brunch": "Unknown Meal",          # ignored
              "dinner": 42},                     # non-string ignored
    }})
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True
    assert r.json()["mess_menu"]["0"]["dinner"] == "Egg Curry + Chapati"
    body = client.get("/api/profile", headers=h).json()
    assert body["mess_menu_custom"] is True
    assert body["mess_menu"]["0"]["dinner"] == "Egg Curry + Chapati"
    assert body["mess_menu"]["4"]["lunch"] == "Chicken Biryani"
    # Untouched cells still show the seed dish.
    assert body["mess_menu"]["0"]["lunch"] == \
        seed_data.MESS_TIMETABLE[0]["lunch"][0]["name"]
    assert "9" not in body["mess_menu"]


def test_snapshot_uses_custom_mess_dish():
    db = store.session()
    user = store.get_or_create_user(db, "profile-snapshot-user")
    store.save_mess_menu(db, user, {"0": {"dinner": "Egg Curry + Chapati"}})
    monday_dinner = datetime(2026, 12, 14, 19, 30)  # a Monday
    assert monday_dinner.weekday() == 0
    snap = store.build_snapshot(db, user, monday_dinner)
    assert snap["mess"]["available"] is True
    assert snap["mess"]["dishes"] == [
        {"name": "Egg Curry + Chapati", "veg": True,
         "fried": False, "heavy": False}]
    # A cell the user left unset still falls back to the seed dish.
    monday_lunch = datetime(2026, 12, 14, 13, 0)
    snap = store.build_snapshot(db, user, monday_lunch)
    assert snap["mess"]["dishes"] == seed_data.MESS_TIMETABLE[0]["lunch"]
    db.close()


def _stub(intent, reply="noted", slots=None):
    def _f(message, context, history=None):
        return {"intent": intent, "slots": slots or {}, "reply": reply}
    return _f


def test_chat_set_mess_menu_saves_and_repicks(monkeypatch):
    h = _fresh_headers()
    monkeypatch.setattr(llm, "understand_chat", _stub(
        "set_mess_menu",
        slots={"day": "monday", "meal": "dinner",
               "dish": "Egg Curry + Chapati"}))
    r = client.post("/api/chat", headers=h, json={
        "message": "Monday dinner in mess is egg curry and chapati",
        "at": "2026-12-14T19:30:00"})  # Monday dinner
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["intent"] == "set_mess_menu"
    assert body["action"]["changed"] is True
    assert body["action"]["day"] == "monday"
    assert body["action"]["meal"] == "dinner"
    assert "Egg Curry + Chapati" in body["reply"]
    # The refreshed decision serves the new mess dish. Since the
    # 12 Dec scoring rebalance a healthy Rs.1000 week headlines an
    # outside pick, so the mess dish is in alternatives as the Rs.0
    # fallback rather than automatically the recommendation.
    decision = body["decision"]
    options = [decision["recommendation"]] + decision["alternatives"]
    mess = [o for o in options if o["type"] == "mess"]
    assert mess and mess[0]["dish"] == "Egg Curry + Chapati"
    # And it persisted to the profile.
    profile = client.get("/api/profile", headers=h).json()
    assert profile["mess_menu_custom"] is True
    assert profile["mess_menu"]["0"]["dinner"] == "Egg Curry + Chapati"


def test_chat_set_mess_menu_missing_slots_asks(monkeypatch):
    h = _fresh_headers()
    monkeypatch.setattr(llm, "understand_chat", _stub(
        "set_mess_menu", slots={"day": None, "meal": None, "dish": None}))
    r = client.post("/api/chat", headers=h, json={
        "message": "mess menu changed",
        "at": "2026-12-14T19:30:00"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["action"]["changed"] is False
    assert "Which day" in body["reply"]
    # Nothing was invented or saved.
    profile = client.get("/api/profile", headers=h).json()
    assert profile["mess_menu_custom"] is False


def test_seed_menu_is_real_sagar_menu():
    mon_dinner = seed_data.MESS_TIMETABLE[0]["dinner"][0]
    assert mon_dinner["name"] == "Chicken biriyani"
    assert mon_dinner["veg"] is False and mon_dinner["heavy"] is True
    sat_lunch = seed_data.MESS_TIMETABLE[5]["lunch"][0]
    assert sat_lunch["name"] == "Sadhya + payasam"
    # Every weekday/meal cell is filled in the real menu.
    for day in range(7):
        for meal in ("breakfast", "lunch", "dinner"):
            assert seed_data.MESS_TIMETABLE[day][meal], (day, meal)
