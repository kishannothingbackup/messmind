"""MessMind API — thin layer over the engine and the store.

Every decision response includes the reasoning trace. The engine is
pure; this layer only loads state, calls it, and records what happened.

Sessions are per-request (closed in `get_db`, so a failed request never
leaves a lock behind). All clocks are Asia/Kolkata, whatever the server's
own timezone is.
"""
from __future__ import annotations

import json
import secrets
from datetime import datetime
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from . import benchmark as bench
from . import llm, seed_data, store
from .engine import decide, resolve_meal

app = FastAPI(title="MessMind", version="0.1.0",
              description="Weekly campus eating steward — decision engine API. "
                          "No frontend here; the UI comes later and consumes this API.")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"],
                   allow_headers=["*"])

USER_ID = "demo"


# ---------------------------------------------------------------- schemas
class CommitIn(BaseModel):
    shop_id: str
    dish_id: str


class CheckInIn(BaseModel):
    commit_id: int
    outcome: str  # confirmed | ate_mess | adjusted
    amount: int | None = None


class SkipIn(BaseModel):
    shop_id: str
    reason: str | None = None


class SquadIn(BaseModel):
    name: str
    cap: int
    source: str = "dated"
    veg: bool = False
    no_deep_fried: bool = False


class BlindIn(BaseModel):
    active: bool
    anon_min_cap: int = 45
    anon_veg: bool = False
    anon_no_deep_fried: bool = False


class PingIn(BaseModel):
    shop_id: str
    status: str  # open | closed | crowded
    mins_ago: int = 0


class OnboardingIn(BaseModel):
    weekly_allowance: int = 750
    veg: bool = False
    no_deep_fried: bool = False
    high_protein: bool = False
    heavy_frequency: str = "sometimes"


class DecideIn(BaseModel):
    scenario: str | None = None
    at: str | None = None  # ISO datetime override (demo / testing)


class RegisterIn(BaseModel):
    email: str
    password: str
    name: str = "Kishan"


class LoginIn(BaseModel):
    email: str
    password: str


# ---------------------------------------------------------------- helpers
def get_db():
    db = store.session()
    try:
        yield db
    finally:
        db.close()


def get_current_user(db: Session = Depends(get_db),
                     authorization: str | None = Header(default=None)) -> str:
    """No token -> the shared demo user (demo page, first look).
    A valid Bearer token -> that account. An invalid token -> 401, so a
    stale login never silently shows someone else's week."""
    if not authorization:
        return USER_ID
    scheme, _, raw = authorization.partition(" ")
    if scheme.lower() != "bearer" or not raw:
        raise HTTPException(401, "invalid authorization header")
    user = store.user_for_token(db, raw)
    if not user:
        raise HTTPException(401, "invalid or expired token")
    return user.id


def _now(at: str | None) -> datetime:
    return datetime.fromisoformat(at) if at else store.now_ist()


def _find_dish(shop_id: str, dish_id: str, meal: str):
    for shop in seed_data.EATERIES:
        if shop["id"] == shop_id:
            for dish in shop.get("menu", {}).get(meal, []):
                if dish["dish_id"] == dish_id:
                    return shop, dish
    return None, None


def _decide(db: Session, at: str | None, scenario: str | None,
             user_id: str):
    now = _now(at)
    user = store.get_or_create_user(db, user_id)
    scen = None
    if scenario:
        scen = seed_data.SCENARIOS.get(scenario)
        if not scen:
            raise HTTPException(400, f"unknown scenario: {scenario}")
        now = datetime.fromisoformat(scen["now"])
    snap = store.build_snapshot(db, user, now, scen)
    decision = decide(snap)
    db.add(store.DecisionLog(user_id=user_id, ts=now.isoformat(),
                             scenario=scenario,
                             decision_json=json.dumps(decision)))
    db.commit()
    decision["explanation"] = llm.explain_decision(decision)
    return decision


# ---------------------------------------------------------------- routes
@app.get("/", response_class=FileResponse)
def root():
    # The live demo screen: plain, functional, talks to the real API.
    # It is a demo, not the final frontend — Kishan rebuilds that.
    return FileResponse(
        Path(__file__).resolve().parent.parent / "static" / "index.html",
        media_type="text/html")


@app.get("/api")
def api_info():
    return {"app": "MessMind", "version": "0.1.0",
            "docs": "/docs", "health": "/api/health",
            "demo": "/", "note": "Frontend lives at / — login, pick, chat, logs."}


@app.get("/api/health")
def health(probe: bool = False, model: str | None = None):
    # Probe the database too: a plain {"ok": true} hides a dead store,
    # which is exactly how a 500 on /api/today went unnoticed at first.
    # The error text never contains credentials (libpq reports host/db/user
    # only), but keep it short anyway.
    db_status, db_error = "ok", None
    try:
        db = store.session()
        db.execute(text("SELECT 1"))
        db.close()
    except Exception as exc:  # noqa: BLE001 - surfaced in health only
        db_status, db_error = "error", str(exc)[:300]
    out = {"ok": True, "llm": bool(llm.GEMINI_API_KEY),
           "db": db_status, "db_error": db_error}
    if probe:
        out["llm_probe"] = llm.probe_llm(model)
    return out


@app.get("/api/today")
def today(scenario: str | None = None, at: str | None = None,
          db: Session = Depends(get_db),
          user_id: str = Depends(get_current_user)):
    return _decide(db, at, scenario, user_id)


@app.post("/api/decide")
def decide_endpoint(body: DecideIn, db: Session = Depends(get_db),
                    user_id: str = Depends(get_current_user)):
    return _decide(db, body.at, body.scenario, user_id)


@app.get("/api/scenarios")
def scenarios():
    return {k: {"label": v["label"], "now": v["now"]}
            for k, v in seed_data.SCENARIOS.items()}


@app.post("/api/seed/{scenario}")
def seed_scenario(scenario: str, db: Session = Depends(get_db),
                  user_id: str = Depends(get_current_user)):
    """Load a demo state into the live store (reset + apply scenario)."""
    scen = seed_data.SCENARIOS.get(scenario)
    if not scen:
        raise HTTPException(400, f"unknown scenario: {scenario}")
    user = store.get_or_create_user(db, user_id)
    store.reset_user(db, user)
    user.weekly_allowance = scen["weekly_allowance"]
    user.week_start = scen["week_start"]
    user.next_class_at = scen.get("next_class_at")
    db.commit()
    now = datetime.fromisoformat(scen["now"])
    meal, _ = resolve_meal(now)
    for c in scen.get("pending_commits", []):
        shop, dish = _find_dish(c["shop_id"], c["dish_id"], meal)
        store.commit_meal(db, user, now, c["shop_id"], c["dish_id"],
                          dish["name"] if dish else c["dish_id"],
                          c["amount"], bool(dish and dish.get("heavy")), meal)
    for h in scen.get("history", []):
        db.add(store.MealEvent(user_id=user_id, ts=f"{h['date']}T12:40:00",
                               meal=h["meal"], shop_id=h["shop_id"], dish_id="",
                               dish_name="", cost=h["cost"], heavy=h["heavy"],
                               status="confirmed"))
    for m in scen.get("squad", []):
        db.add(store.SquadMember(user_id=user_id, name=m["name"], cap=m["cap"],
                                 source=m["source"], set_days_ago=m["set_days_ago"],
                                 veg=m["veg"], no_deep_fried=m["no_deep_fried"]))
    db.commit()
    return {"seeded": scenario, "label": scen["label"]}


@app.post("/api/reset")
def reset(db: Session = Depends(get_db),
          user_id: str = Depends(get_current_user)):
    user = store.get_or_create_user(db, user_id)
    store.reset_user(db, user)
    return {"reset": True}


@app.post("/api/commit")
def commit(body: CommitIn, db: Session = Depends(get_db),
           user_id: str = Depends(get_current_user)):
    """Tap-to-commit: provisionally deduct the dish price. Rule: money loop."""
    user = store.get_or_create_user(db, user_id)
    now = store.now_ist()
    meal, _ = resolve_meal(now)
    shop, dish = _find_dish(body.shop_id, body.dish_id, meal)
    if not dish:
        raise HTTPException(404, "dish not on the menu for this meal")
    ev = store.commit_meal(db, user, now, body.shop_id, body.dish_id,
                           dish["name"], int(dish["price"]),
                           bool(dish.get("heavy")), meal)
    return {"commit_id": ev.id, "status": "committed", "amount": ev.cost,
            "dish": dish["name"], "shop": shop["name"],
            "note": "Provisionally deducted. Confirm or correct it next time you open the app."}


@app.post("/api/check-in")
def check_in(body: CheckInIn, db: Session = Depends(get_db),
             user_id: str = Depends(get_current_user)):
    """Lazy confirmation banner. outcome: confirmed | ate_mess | adjusted."""
    user = store.get_or_create_user(db, user_id)
    ev = store.check_in(db, user, body.commit_id, body.outcome, body.amount)
    if not ev:
        raise HTTPException(404, "no such pending commit")
    return {"commit_id": ev.id, "status": ev.status, "amount": ev.cost}


@app.post("/api/skip")
def skip(body: SkipIn, db: Session = Depends(get_db),
         user_id: str = Depends(get_current_user)):
    """Rule 9: 1st = note, 2nd = 7-day mute + why, 3rd = hide."""
    user = store.get_or_create_user(db, user_id)
    rec = store.record_skip(db, user, body.shop_id, body.reason)
    out = {"shop_id": body.shop_id, "skip_count": rec.count,
           "muted_until": rec.muted_until, "hidden": bool(rec.hidden)}
    if rec.count == 2:
        out["ask_why"] = True
        out["why_options"] = ["too_far", "too_costly", "didnt_like", "friends_no"]
    if body.reason:
        shop = next((s for s in seed_data.EATERIES if s["id"] == body.shop_id), None)
        out["learned"] = llm.narrate_learning(
            shop["name"] if shop else body.shop_id, body.reason)
    return out


@app.get("/api/week")
def week(db: Session = Depends(get_db),
         user_id: str = Depends(get_current_user)):
    user = store.get_or_create_user(db, user_id)
    now = store.now_ist()
    wn = store.week_numbers(db, user, now)
    history = store.recent_history(db, user, now)
    pending = [{"id": e.id, "shop_id": e.shop_id, "dish": e.dish_name,
                "amount": e.cost, "meal": e.meal, "ts": e.ts}
               for e in db.query(store.MealEvent)
               .filter_by(user_id=user_id, status="committed").all()]
    return {"allowance": user.weekly_allowance, **wn, "history": history,
            "pending_commits": pending,
            "habits": seed_data.WEEKDAY_HABITS}


@app.post("/api/onboarding")
def onboarding(body: OnboardingIn, db: Session = Depends(get_db),
               user_id: str = Depends(get_current_user)):
    """3-question cold start: budget, veg?, heavy-food frequency."""
    user = store.get_or_create_user(db, user_id)
    user.weekly_allowance = body.weekly_allowance
    user.veg = body.veg
    user.no_deep_fried = body.no_deep_fried
    user.high_protein = body.high_protein
    user.heavy_frequency = body.heavy_frequency
    db.commit()
    return {"ok": True, "allowance": user.weekly_allowance}


@app.get("/api/squad")
def get_squad(db: Session = Depends(get_db),
              user_id: str = Depends(get_current_user)):
    store.get_or_create_user(db, user_id)
    return [{"name": m.name, "cap": m.cap, "source": m.source,
             "set_days_ago": m.set_days_ago, "veg": bool(m.veg),
             "no_deep_fried": bool(m.no_deep_fried)}
            for m in db.query(store.SquadMember).filter_by(user_id=user_id).all()]


@app.post("/api/squad")
def add_squad_member(body: SquadIn, db: Session = Depends(get_db),
                     user_id: str = Depends(get_current_user)):
    store.get_or_create_user(db, user_id)
    db.add(store.SquadMember(user_id=user_id, name=body.name, cap=body.cap,
                             source=body.source, veg=body.veg,
                             no_deep_fried=body.no_deep_fried))
    db.commit()
    return {"ok": True, "name": body.name, "cap": body.cap}


@app.post("/api/squad/blind")
def blind_session(body: BlindIn, db: Session = Depends(get_db),
                  user_id: str = Depends(get_current_user)):
    """Blind session: anonymous min cap, nobody's numbers exposed."""
    store.get_or_create_user(db, user_id)
    if not body.active:
        for b in db.query(store.BlindSession).filter_by(user_id=user_id, active=True).all():
            b.active = False
        db.commit()
        return {"active": False}
    code = secrets.token_hex(3)
    db.add(store.BlindSession(id=code, user_id=user_id,
                              anon_min_cap=body.anon_min_cap,
                              anon_veg=body.anon_veg,
                              anon_no_deep_fried=body.anon_no_deep_fried,
                              active=True,
                              created_at=store.now_ist().isoformat()))
    db.commit()
    return {"active": True, "code": code, "anon_min_cap": body.anon_min_cap}


@app.post("/api/ping")
def ping(body: PingIn, db: Session = Depends(get_db)):
    """Crowd ping: shop availability with a timestamp. Staleness is computed."""
    db.add(store.Ping(shop_id=body.shop_id, status=body.status,
                      mins_ago=body.mins_ago,
                      created_at=store.now_ist().isoformat()))
    db.commit()
    return {"ok": True, "shop_id": body.shop_id, "status": body.status}


@app.post("/api/auth/register")
def register(body: RegisterIn, db: Session = Depends(get_db)):
    """Create an account. The demo user keeps working without one."""
    email = body.email.strip().lower()
    if "@" not in email or len(body.password) < 6:
        raise HTTPException(400, "a valid email and a 6+ character password")
    if db.query(store.User).filter_by(email=email).first():
        raise HTTPException(400, "an account with this email already exists")
    user = store.User(id=secrets.token_hex(8), email=email,
                      password_hash=store.hash_password(body.password),
                      name=body.name)
    db.add(user)
    db.commit()
    for m in seed_data.DEFAULT_SQUAD:
        db.add(store.SquadMember(user_id=user.id, name=m["name"], cap=m["cap"],
                                 source=m["source"], set_days_ago=m["set_days_ago"],
                                 veg=m["veg"], no_deep_fried=m["no_deep_fried"]))
    db.commit()
    token = store.create_token(db, user.id)
    return {"token": token,
            "user": {"id": user.id, "email": user.email, "name": user.name}}


@app.post("/api/auth/login")
def login(body: LoginIn, db: Session = Depends(get_db)):
    user = db.query(store.User).filter_by(email=body.email.strip().lower()).first()
    if not user or not store.verify_password(body.password, user.password_hash):
        raise HTTPException(401, "wrong email or password")
    token = store.create_token(db, user.id)
    return {"token": token,
            "user": {"id": user.id, "email": user.email, "name": user.name}}


@app.post("/api/auth/logout")
def logout(db: Session = Depends(get_db),
           authorization: str | None = Header(default=None)):
    if authorization:
        _, _, raw = authorization.partition(" ")
        if raw:
            store.revoke_token(db, raw)
    return {"ok": True}


@app.get("/api/auth/me")
def me(db: Session = Depends(get_db),
       authorization: str | None = Header(default=None)):
    if not authorization:
        return {"id": USER_ID, "email": None, "demo": True}
    _, _, raw = authorization.partition(" ")
    user = store.user_for_token(db, raw) if raw else None
    if not user:
        raise HTTPException(401, "invalid or expired token")
    return {"id": user.id, "email": user.email, "name": user.name,
            "demo": False}


@app.get("/api/benchmark")
def benchmark_info():
    return {"cases": len(bench.build_cases()),
            "categories": bench.CATEGORIES,
            "note": "POST /api/benchmark/run to execute. ?live=true attempts "
                    "the LLM baselines (needs GEMINI_API_KEY); without it they "
                    "are reported pending. The engine number is a spec check, "
                    "never a benchmark result."}


@app.post("/api/benchmark/run")
def benchmark_run(live: bool = False):
    return bench.run(live_llm=live)
