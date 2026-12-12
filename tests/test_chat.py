"""HTTP tests for POST /api/chat — the real AI chat.

The model is stubbed (llm.understand_chat monkeypatched): these tests
prove the server executes intents deterministically from the engine's
own numbers, and that a dead model returns 502 instead of a canned
answer. Runs against a throwaway SQLite file.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

DB = "/tmp/test_messmind_chat.db"
if os.path.exists(DB):
    os.remove(DB)
os.environ["DATABASE_URL"] = f"sqlite:///{DB}"

from app import llm, store  # noqa: E402
store._engine = None
store._Session = None

from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)
SUNDAY_DINNER = "2026-12-20T19:30:00"  # Sunday dinner: mess serves kanji


def _stub(intent, reply="noted", slots=None):
    def _f(message, context, history=None):
        return {"intent": intent, "slots": slots or {}, "reply": reply}
    return _f


def test_chat_cheaper_honest_when_already_cheapest(monkeypatch):
    # Thursday: cap Rs.0, so the engine's top pick is the Rs.0 mess,
    # already the cheapest possible, and "cheaper" must say so, not
    # invent one. (Rush used to serve here; since the 12 Dec scoring
    # rebalance rush headlines the Rs.42 Aryaas chapati instead.)
    monkeypatch.setattr(llm, "understand_chat", _stub("cheaper"))
    before = client.get("/api/today", params={"scenario": "thursday"}).json()
    assert before["recommendation"]["landed_cost"] == 0
    r = client.post("/api/chat", json={"message": "show a cheaper option",
                                       "scenario": "thursday"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["intent"] == "cheaper"
    assert body["action"]["changed"] is False
    assert body["decision"]["recommendation"] == before["recommendation"]
    assert "cheapest" in body["reply"].lower()


def _fake_decision():
    return {
        "meal": "lunch", "recommendation": {
            "type": "outside", "shop_id": "s1", "shop_name": "Expensive Place",
            "dish": "Fancy Thali", "dish_id": "d1", "landed_cost": 100,
            "travel_mins": 5, "travel_mode": "walk", "score": 80.0,
            "tight": False, "unverified": False, "reasons": ["tasty"]},
        "alternatives": [
            {"type": "outside", "shop_id": "s2", "shop_name": "Cheap Corner",
             "dish": "Plain Dosa", "dish_id": "d2", "landed_cost": 50,
             "travel_mins": 8, "travel_mode": "walk", "score": 70.0,
             "tight": False, "unverified": False, "reasons": ["cheap"]},
            {"type": "outside", "shop_id": "s3", "shop_name": "Mid Spot",
             "dish": "Veg Meals", "dish_id": "d3", "landed_cost": 80,
             "travel_mins": 6, "travel_mode": "walk", "score": 75.0,
             "tight": False, "unverified": False, "reasons": []}],
        "budget": {"money_left": 400, "safe_today": 57, "meal_cap": 57,
                   "allowance": 750, "days_left": 7},
        "explanation": "",
    }


def test_chat_act_cheaper_swaps_to_cheapest():
    from app.main import _chat_act
    decision = _fake_decision()
    reply, action, new = _chat_act(None, {}, None, None, None, None,
                                   decision, "cheaper", {}, "")
    assert action["changed"] is True
    assert new["recommendation"]["dish"] == "Plain Dosa"
    assert new["recommendation"]["landed_cost"] == 50
    assert "50" in reply and "Fancy Thali" not in reply
    assert any(a["dish"] == "Fancy Thali" for a in new["alternatives"])


def test_chat_skip_rush_pick_repicks_mess(monkeypatch):
    # Since the 12 Dec scoring rebalance, rush headlines the Aryaas
    # chapati (tight by auto) with mess as fallback; skipping it must
    # surface the mess, not the same chapati again.
    monkeypatch.setattr(llm, "understand_chat", _stub("skip"))
    before = client.get("/api/today", params={"scenario": "rush"}).json()
    assert before["recommendation"]["shop_id"] == "sree_aryaas"
    r = client.post("/api/chat", json={"message": "i dont feel like eating that",
                                       "scenario": "rush"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["action"]["changed"] is True
    assert body["decision"]["recommendation"]["type"] == "mess"
    assert body["decision"]["recommendation"]["dish"] != before["recommendation"]["dish"]


def test_chat_skip_mess_monday_nothing_fits(monkeypatch):
    # Monday's meal cap is Rs.7, so with the mess skipped nothing
    # outside fits — the chat must say so, not invent a pick.
    monkeypatch.setattr(llm, "understand_chat", _stub("skip"))
    r = client.post("/api/chat", json={"message": "i dont feel like eating that",
                                       "scenario": "monday"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["decision"]["recommendation"] is None
    assert "Nothing else fits" in body["reply"]


def test_chat_skip_repicks_and_records(monkeypatch):
    monkeypatch.setattr(llm, "understand_chat", _stub("skip"))
    before = client.get("/api/today", params={"at": SUNDAY_DINNER}).json()
    old_dish = before["recommendation"]["dish"]
    r = client.post("/api/chat", json={"message": "i dont feel like eating that",
                                       "at": SUNDAY_DINNER})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["action"]["changed"] is True
    assert body["decision"]["recommendation"]["dish"] != old_dish
    db = store.session()
    rec = db.query(store.SkipRecord).filter_by(user_id="demo").first()
    db.close()
    assert rec is not None and rec.count == 1


def test_chat_set_allowance_monday(monkeypatch):
    monkeypatch.setattr(llm, "understand_chat",
                        _stub("set_allowance", slots={"amount": 850}))
    r = client.post("/api/chat", json={"message": "update my money left to 850rs",
                                       "scenario": "monday"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["intent"] == "set_allowance"
    assert body["decision"]["budget"]["money_left"] == 850
    assert "850" in body["reply"]


def test_chat_model_down_returns_502(monkeypatch):
    monkeypatch.setattr(llm, "understand_chat", lambda *a, **k: None)
    r = client.post("/api/chat", json={"message": "hello",
                                       "scenario": "monday"})
    assert r.status_code == 502, r.text
    assert "canned" not in r.text.lower()


def test_chat_other_passes_model_reply_through(monkeypatch):
    monkeypatch.setattr(llm, "understand_chat",
                        _stub("other", reply="Mess is free today, so eat there."))
    before = client.get("/api/today", params={"scenario": "monday"}).json()
    r = client.post("/api/chat", json={"message": "what should i do?",
                                       "scenario": "monday"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["reply"] == "Mess is free today, so eat there."
    assert body["decision"]["recommendation"] == before["recommendation"]
