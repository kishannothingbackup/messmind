"""MessMind API — thin layer over the engine and the store.

Every decision response includes the reasoning trace. The engine is
pure; this layer only loads state, calls it, and records what happened.

Sessions are per-request (closed in `get_db`, so a failed request never
leaves a lock behind). All clocks are Asia/Kolkata, whatever the server's
own timezone is.
"""
from __future__ import annotations

import json
import re
import secrets
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import benchmark as bench
from . import llm, ranking, seed_data, store
from .engine import decide, resolve_meal, resolve_meal_slot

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


class FriendIn(BaseModel):
    username: str | None = None
    email: str | None = None  # legacy key; treated as a username lookup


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
    weekly_allowance: int = 1000
    veg: bool = False
    no_deep_fried: bool = False
    high_protein: bool = False
    heavy_frequency: str = "sometimes"


class ProfileIn(BaseModel):
    """Any subset; only the fields sent are updated."""
    name: str | None = None
    weekly_allowance: int | None = Field(default=None, gt=0, le=100000)
    veg: bool | None = None
    no_deep_fried: bool | None = None
    high_protein: bool | None = None
    heavy_frequency: str | None = None


class MessMenuIn(BaseModel):
    # {"0".."6": {"breakfast"|"lunch"|"dinner": dish name}} — sanitised
    # in store.clean_mess_menu; unknown days/meals are ignored.
    mess_menu: dict = {}


class DecideIn(BaseModel):
    scenario: str | None = None
    at: str | None = None  # ISO datetime override (demo / testing)


class ChatHistoryIn(BaseModel):
    role: str = "user"
    text: str = ""


class ChatIn(BaseModel):
    message: str
    scenario: str | None = None
    at: str | None = None  # ISO datetime override (demo / testing)
    history: list[ChatHistoryIn] = []


class RegisterIn(BaseModel):
    username: str
    password: str
    name: str | None = None


class LoginIn(BaseModel):
    username: str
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
    # store.parse_at converts tz-aware input (the calendar picker
    # sends UTC "Z") to naive IST; naive input is assumed IST.
    return store.parse_at(at) if at else store.now_ist()


def _find_dish(db, shop_id: str, dish_id: str, meal: str):
    # DB catalog rows (synced from verified seed data), so commits
    # price from the same source the AI ranked from.
    for shop in store.catalog_from_db(db):
        if shop["id"] == shop_id:
            for dish in shop.get("menu", {}).get(meal, []):
                if dish["dish_id"] == dish_id:
                    return shop, dish
    return None, None


def _snapshot(db: Session, at: str | None, scenario: str | None,
              user_id: str):
    """Build the engine snapshot (seeded scenario or live DB)."""
    now = _now(at)
    user = store.get_or_create_user(db, user_id)
    scen = None
    if scenario:
        scen = seed_data.SCENARIOS.get(scenario)
        if not scen:
            raise HTTPException(400, f"unknown scenario: {scenario}")
        now = datetime.fromisoformat(scen["now"])
    return store.build_snapshot(db, user, now, scen), now, user, scen


def _run_decision(db: Session, snap: dict, now: datetime,
                  user_id: str, scenario: str | None):
    """Guardrails first, then (live only) the LLM ranker.

    decide() applies every hard rule and returns the allowed
    candidate pool plus a deterministic fallback ranking. For live
    decisions the model ranks a prefiltered slice of that pool; the
    ranking is validated dish_id by dish_id and cached. Scenario
    decisions stay deterministic so demo/benchmark numbers are
    stable. Any model/cache failure leaves the labelled fallback —
    never a fake AI pick."""
    decision = decide(snap)
    pool = decision.pop("_candidate_pool", [])
    if scenario is not None:
        ranking.apply_fallback(decision, "scenario state, deterministic")
    elif pool:
        try:
            memory = _memory_row(db, user_id)
            decision["_candidate_pool"] = pool  # context builder reads mess
            context = ranking.build_ranking_context(
                decision, snap, memory.report_text if memory else None)
            decision.pop("_candidate_pool", None)
            shortlist = ranking.prefilter_candidates(pool)
            allowed = {c["dish_id"] for c in shortlist}
            key = ranking.cache_key(user_id, decision, context, shortlist)
            validated = ranking.cache_get(db, key, now, allowed)
            if validated is not None:
                ranking.apply_ranking(decision, pool, validated,
                                      from_cache=True)
            else:
                raw = llm.rank_candidates(
                    context,
                    [ranking.candidate_for_prompt(c) for c in shortlist])
                validated = ranking.validate_ranking(raw, allowed)
                if validated is not None:
                    ranking.cache_put(db, key, user_id, validated, now)
                    ranking.apply_ranking(decision, pool, validated)
                else:
                    ranking.apply_fallback(
                        decision,
                        "AI ranker unavailable or returned an invalid ranking")
        except Exception:  # noqa: BLE001 - ranking must never break decide
            try:
                db.rollback()
            except Exception:  # noqa: BLE001
                pass
            if decision.get("ranking_source") != "ai":
                ranking.apply_fallback(decision, "AI ranker error")
    else:
        ranking.apply_fallback(decision, "no candidate fits the guardrails")
    decision.pop("_candidate_pool", None)
    decision.pop("_rollover_note", None)
    db.add(store.DecisionLog(user_id=user_id, ts=now.isoformat(),
                             scenario=scenario,
                             decision_json=json.dumps(decision)))
    db.commit()
    decision["explanation"] = llm.explain_decision(decision)
    return decision


def _decide(db: Session, at: str | None, scenario: str | None,
             user_id: str):
    snap, now, user, scen = _snapshot(db, at, scenario, user_id)
    return _run_decision(db, snap, now, user_id, scenario)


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
def health(probe: bool = False, model: str | None = None,
           catalog: bool = False):
    # Probe the database too: a plain {"ok": true} hides a dead store,
    # which is exactly how a 500 on /api/today went unnoticed at first.
    # The error text never contains credentials (libpq reports host/db/user
    # only), but keep it short anyway.
    db_status, db_error = "ok", None
    catalog_info = None
    try:
        db = store.session()
        db.execute(text("SELECT 1"))
        if catalog:
            # Prove prod DB catalog state (counts/version/match)
            # without DB access. No secrets in this payload.
            catalog_info = store.catalog_status(db)
        db.close()
    except Exception as exc:  # noqa: BLE001 - surfaced in health only
        db_status, db_error = "error", str(exc)[:300]
    out = {"ok": True, "llm": bool(llm.GEMINI_API_KEY),
           "db": db_status, "db_error": db_error}
    if probe:
        out["llm_probe"] = llm.probe_llm(model)
    if catalog:
        out["catalog"] = catalog_info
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


# ---------------------------------------------------------------- learning
def _memory_row(db: Session, user_id: str):
    return db.query(store.UserMemory).filter_by(user_id=user_id).first()


def _event_summary_lines(events: list[dict], limit: int = 30) -> list[str]:
    """Compact one-line-per-event summary for the memory report prompt.
    Facts only — the model may not add anything beyond these lines."""
    lines = []
    for e in events[-limit:]:
        bits = [str(e.get("ts", ""))[:16], e.get("kind") or ""]
        if e.get("intent"):
            bits.append(f"intent={e['intent']}")
        if e.get("shop_name"):
            bits.append(str(e["shop_name"]))
        if e.get("dish_name"):
            bits.append(str(e["dish_name"]))
        if e.get("cost") is not None:
            bits.append(f"Rs.{e['cost']}")
        lines.append(" ".join(b for b in bits if b))
    return lines


def _maybe_refresh_memory(db: Session, user) -> None:
    """Refresh the LLM memory report when enough new events exist:
    >=10 since the stored report, or >=5 with no report yet. Any
    failure (model down, DB hiccup) keeps the old row and is
    swallowed — memory is context, never load-bearing."""
    try:
        count = (db.query(store.LearningEvent)
                 .filter_by(user_id=user.id).count())
        row = _memory_row(db, user.id)
        due = (count - row.event_count >= 10) if row else (count >= 5)
        if not due:
            return
        now = store.now_ist()
        patterns = store.learned_patterns(db, user, now)
        events = store.learning_event_dicts(db, user.id)
        report = llm.write_memory_report(
            patterns, _event_summary_lines(events))
        if not report:
            return
        if row is None:
            row = store.UserMemory(user_id=user.id)
            db.add(row)
        row.report_text = report
        row.patterns_json = json.dumps(patterns)
        row.event_count = count
        row.updated_at = now.isoformat()
        db.commit()
    except Exception:  # noqa: BLE001 - memory refresh is best-effort
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------- chat
def _chat_context(decision: dict, memory_report: str | None = None) -> dict:
    """The compact decision the model is allowed to talk about."""
    rec = decision.get("recommendation") or {}
    ctx = {
        "meal": decision.get("meal"),
        "meal_weekday": decision.get("meal_weekday"),
        "meal_date": decision.get("meal_date"),
        "is_next_meal": decision.get("is_next_meal"),
        "recommendation": {"dish": rec.get("dish"), "shop": rec.get("shop_name"),
                           "landed_cost": rec.get("landed_cost"),
                           "type": rec.get("type")},
        "alternatives": [{"dish": a.get("dish"), "shop": a.get("shop_name"),
                          "landed_cost": a.get("landed_cost"),
                          "travel_mins": a.get("travel_mins")}
                         for a in decision.get("alternatives", [])[:6]],
        "blocked": [{"dish": b.get("dish"), "shop": b.get("shop_name"),
                     "why": b.get("why")}
                    for b in decision.get("blocked", [])[:6]],
        "budget": decision.get("budget", {}),
        "learned_notes": decision.get("learned_notes", []),
        "ranking_source": decision.get("ranking_source"),
        "ai_reasons": decision.get("ai_reasons", {}),
        "mess_note": decision.get("mess_note"),
    }
    if memory_report:
        # What the app remembers about this user's habits, written
        # from mined patterns. Context for tone and references only;
        # the numbers above still govern every claim.
        ctx["memory_report"] = memory_report
    return ctx


def _budget_update_amount(message: str) -> int | None:
    """Explicit 'update my money left to 850' phrasing: one number plus a
    money word plus an update word. Only a fallback for when the model
    did not already classify the message as a budget change — the model
    is the primary reader, this just catches the exact phrasing."""
    low = message.lower()
    if not any(w in low for w in ("money left", "allowance", "money", "budget")):
        return None
    if not any(w in low for w in ("update", "set", "change", "make")):
        return None
    nums = [int(n.replace(",", "")) for n in re.findall(r"\d[\d,]*", low)]
    nums = [n for n in nums if 0 <= n <= 100000]
    return nums[0] if len(nums) == 1 else None


def _swap_pick(decision: dict, pick: dict):
    """Make an alternative the recommendation, keeping the old pick in
    the alternatives so the user can go back."""
    rec = decision.get("recommendation")
    decision["alternatives"] = [a for a in decision.get("alternatives", [])
                                if a is not pick]
    if rec:
        decision["alternatives"].append(rec)
    decision["recommendation"] = pick
    decision["explanation"] = llm.explain_decision(decision)


def _pick_line(rec: dict) -> str:
    return f"{rec.get('dish')} at {rec.get('shop_name')}, ₹{rec.get('landed_cost')} a head"


_WEEKDAY_NAMES = ("monday", "tuesday", "wednesday", "thursday",
                  "friday", "saturday", "sunday")


def _parse_weekday(raw, now: datetime) -> int | None:
    """'monday'..'sunday' (full or 3-letter), or today/tomorrow relative
    to now. Anything else is None — the caller asks, never guesses."""
    if not isinstance(raw, str):
        return None
    word = raw.strip().lower()
    if word == "today":
        return now.weekday()
    if word == "tomorrow":
        return (now.weekday() + 1) % 7
    for i, name in enumerate(_WEEKDAY_NAMES):
        if word == name or word == name[:3]:
            return i
    return None


def _chat_act(db: Session, snap: dict, now: datetime, user,
              scenario: str | None, user_id: str, decision: dict,
              intent: str, slots: dict, draft: str):
    """Execute one chat intent deterministically. Returns
    (reply, action, decision). For action intents the reply is composed
    here from the executed outcome — the model's draft was written
    before the action ran, so it cannot know the result. For plain
    questions the model's own reply is returned unchanged."""
    rec = decision.get("recommendation") or {}
    budget = decision.get("budget", {})

    if intent == "cheaper":
        cur = rec.get("landed_cost")
        cheaper = [a for a in decision.get("alternatives", [])
                   if a.get("landed_cost") is not None
                   and (cur is None or a["landed_cost"] < cur)]
        if not cheaper:
            return (f"{_pick_line(rec)} is already the cheapest fitting option — "
                    "and the mess is ₹0 whenever it is serving.",
                    {"type": "cheaper", "changed": False}, decision)
        pick = min(cheaper, key=lambda a: a["landed_cost"])
        saved = (cur or 0) - pick["landed_cost"]
        _swap_pick(decision, pick)
        return (f"Cheapest fitting pick is {_pick_line(pick)} — ₹{saved} less. "
                "That's the pick now.",
                {"type": "cheaper", "changed": True, "dish": pick["dish"],
                 "shop": pick["shop_name"]}, decision)

    if intent == "different":
        alts = decision.get("alternatives", [])
        if not alts:
            return ("There's nothing else that fits every rule right now.",
                    {"type": "different", "changed": False}, decision)
        pick = alts[0]
        _swap_pick(decision, pick)
        return (f"Switched to {_pick_line(pick)}.",
                {"type": "different", "changed": True, "dish": pick["dish"],
                 "shop": pick["shop_name"]}, decision)

    if intent == "skip":
        if not rec:
            return ("There's no current pick to skip.",
                    {"type": "skip", "changed": False}, decision)
        shop_id = rec.get("shop_id")
        if scenario is None:
            store.record_skip(db, user, shop_id,
                              reason="chat: didn't feel like it")
        # This conversation's re-pick excludes it now (rule 9's mute,
        # applied to this decision only — the stored skip count stays
        # honest at 1, and a second skip mutes it properly). The engine
        # only consults skips for outside shops, so a skipped mess pick
        # also needs the mess switched off for this re-decide.
        snap.setdefault("skips", {})[shop_id] = {
            "count": 2,
            "muted_until": (now.date() + timedelta(days=store.SKIP_MUTE_DAYS)).isoformat(),
            "hidden": False, "last_reason": "chat"}
        if rec.get("type") == "mess":
            snap["mess"] = {"available": False, "dishes": []}
        new = _run_decision(db, snap, now, user_id, scenario)
        new_rec = new.get("recommendation") or {}
        if new_rec:
            reply = (f"Noted — {rec.get('dish')} is off the list for now. "
                     f"New pick: {_pick_line(new_rec)}.")
        else:
            reply = ("Noted — that's off the list. Nothing else fits every rule "
                     "right now; the trace says why.")
        return (reply, {"type": "skip", "changed": True,
                        "skipped": rec.get("dish")}, new)

    if intent == "set_allowance":
        try:
            target = int(slots.get("amount"))
        except (TypeError, ValueError):
            target = None
        if target is None or target < 0 or target > 100000:
            return ("Tell me the number in rupees — for example, "
                    "'set my money left to 850'.",
                    {"type": "set_allowance", "changed": False}, decision)
        week = snap.get("week", {})
        new_allowance = (target + int(week.get("confirmed_spent", 0))
                         + int(week.get("unconfirmed", 0)))
        if scenario is None:
            user.weekly_allowance = new_allowance
            db.commit()
        snap["user"]["weekly_allowance"] = new_allowance
        snap["week"]["weekly_allowance"] = new_allowance
        new = _run_decision(db, snap, now, user_id, scenario)
        nb = new.get("budget", {})
        return (f"Done — money left is now ₹{nb.get('money_left')}. "
                f"Safe today ₹{nb.get('safe_today')}, and this meal's cap is "
                f"₹{nb.get('meal_cap')} a head.",
                {"type": "set_allowance", "changed": True,
                 "money_left": nb.get("money_left")}, new)

    if intent == "set_mess_menu":
        weekday = _parse_weekday(slots.get("day"), now)
        meal = str(slots.get("meal") or "").strip().lower()
        dish = str(slots.get("dish") or "").strip()[:store.MESS_DISH_MAX_LEN]
        if weekday is None or meal not in store.MEALS or not dish:
            return ("Which day and meal is that for, and what's the dish? "
                    "For example: 'Monday dinner in mess is egg curry and chapati'.",
                    {"type": "set_mess_menu", "changed": False}, decision)
        day_name = _WEEKDAY_NAMES[weekday]
        if scenario is None:
            menu = store.saved_mess_menu(user)
            menu.setdefault(str(weekday), {})[meal] = dish
            store.save_mess_menu(db, user, menu)
        # If the edited cell is the meal being decided right now, the
        # snapshot predates the save — patch it so the refreshed
        # decision serves the new dish.
        if weekday == now.weekday() and meal == decision.get("meal"):
            snap["mess"] = {"available": True, "dishes": [
                {"name": dish, "veg": True, "fried": False, "heavy": False}]}
        new = _run_decision(db, snap, now, user_id, scenario)
        return (f"Done — {day_name.capitalize()} {meal} in your mess menu "
                f"is now {dish}.",
                {"type": "set_mess_menu", "changed": True, "day": day_name,
                 "meal": meal, "dish": dish}, new)

    if intent == "veg":
        snap["user"]["veg"] = True
        new = _run_decision(db, snap, now, user_id, scenario)
        new_rec = new.get("recommendation") or {}
        if new_rec:
            return (f"Veg only now — new pick: {_pick_line(new_rec)}.",
                    {"type": "veg", "changed": True}, new)
        return ("Nothing veg fits every rule right now — the trace says why.",
                {"type": "veg", "changed": False}, new)

    if intent == "faster":
        pool = ([rec] if rec else []) + list(decision.get("alternatives", []))
        pool = [p for p in pool if p.get("travel_mins") is not None]
        if not pool:
            return (draft, {"type": "faster", "changed": False}, decision)
        pick = min(pool, key=lambda p: p["travel_mins"])
        if pick is rec:
            return (f"{_pick_line(rec)} is already the fastest — "
                    f"{rec.get('travel_mins')} min by {rec.get('travel_mode')}.",
                    {"type": "faster", "changed": False}, decision)
        _swap_pick(decision, pick)
        return (f"Fastest is {_pick_line(pick)} — {pick.get('travel_mins')} min by "
                f"{pick.get('travel_mode')}. That's the pick now.",
                {"type": "faster", "changed": True, "dish": pick["dish"],
                 "shop": pick["shop_name"]}, decision)

    # explain / budget / greeting / other: the model's own reply.
    return (draft, {"type": intent, "changed": False}, decision)


@app.post("/api/chat")
def chat(body: ChatIn, db: Session = Depends(get_db),
         user_id: str = Depends(get_current_user)):
    """Real AI chat: Gemini reads the message against the live decision
    and says what the user wants; the server then executes it with the
    engine's own numbers. The model never invents a shop, a price or a
    pick. If the model cannot be reached, this returns 502 instead of a
    canned answer."""
    msg = (body.message or "").strip()
    if not msg:
        raise HTTPException(400, "empty message")
    if len(msg) > 500:
        raise HTTPException(400, "message too long")
    snap, now, user, scen = _snapshot(db, body.at, body.scenario, user_id)
    decision = _run_decision(db, snap, now, user_id, body.scenario)
    memory = _memory_row(db, user_id)
    parsed = llm.understand_chat(
        msg, _chat_context(decision, memory.report_text if memory else None),
        [{"role": h.role, "text": h.text} for h in body.history])
    if parsed is None:
        raise HTTPException(
            502, "AI unavailable right now — the model could not be reached. "
                 "Try again in a moment.")
    intent = parsed["intent"]
    slots = parsed.get("slots") or {}
    if intent == "other":
        amount = _budget_update_amount(msg)
        if amount is not None:
            intent, slots = "set_allowance", {"amount": amount}
    # The pick on screen when the user spoke — that is what a skip
    # rejects and what faster/cheaper are reacting to, so that is what
    # the learning event records.
    pick_before = decision.get("recommendation") or {}
    reply, action, decision = _chat_act(
        db, snap, now, user, body.scenario, user_id, decision,
        intent, slots, parsed["reply"])
    if body.scenario is None:
        # Scenario chat is a simulator; only live chat teaches.
        heavy, veg = store.dish_tags(pick_before.get("shop_id"),
                                     pick_before.get("dish"), db)
        # Attribute chat learning to the meal slot's weekday
        # (Sunday breakfast discussed Saturday night is Sunday).
        chat_dt = (datetime.fromisoformat(decision["meal_at"])
                   if decision.get("meal_at") else now)
        store.log_learning_event(
            db, user_id, chat_dt, kind="chat", meal=decision.get("meal"),
            intent=intent, shop_id=pick_before.get("shop_id"),
            dish_name=pick_before.get("dish"),
            cost=pick_before.get("landed_cost"),
            travel_mins=pick_before.get("travel_mins"),
            heavy=heavy, veg=veg)
        _maybe_refresh_memory(db, user)
        ranking.cache_invalidate(db, user_id)
    return {"reply": reply, "intent": intent, "action": action,
            "decision": decision}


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
    # Scenario state replaces the judge demo until /api/reset.
    store.reset_user(db, user, restore_judge=False)
    user.weekly_allowance = scen["weekly_allowance"]
    user.week_start = scen["week_start"]
    user.next_class_at = scen.get("next_class_at")
    db.commit()
    now = datetime.fromisoformat(scen["now"])
    meal, _ = resolve_meal(now)
    for c in scen.get("pending_commits", []):
        shop, dish = _find_dish(db, c["shop_id"], c["dish_id"], meal)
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
    # Attribute the commit to the meal slot: committing Sunday
    # breakfast on Saturday night records it on Sunday (and Monday
    # breakfast committed Sunday night lands in the new week).
    meal, _, meal_dt = resolve_meal_slot(now)
    shop, dish = _find_dish(db, body.shop_id, body.dish_id, meal)
    if not dish:
        raise HTTPException(404, "dish not on the menu for this meal")
    ev = store.commit_meal(db, user, meal_dt, body.shop_id, body.dish_id,
                           dish["name"], int(dish["price"]),
                           bool(dish.get("heavy")), meal)
    store.log_learning_event(
        db, user_id, meal_dt, kind="commit", meal=meal,
        shop_id=body.shop_id, dish_name=dish["name"],
        cost=int(dish["price"]), travel_mins=shop["walk_mins"],
        heavy=bool(dish.get("heavy")), veg=bool(dish.get("veg")))
    ranking.cache_invalidate(db, user_id)
    _maybe_refresh_memory(db, user)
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
    heavy, veg = store.dish_tags(ev.shop_id, ev.dish_name, db)
    store.log_learning_event(
        db, user_id, store.now_ist(), kind="checkin", meal=ev.meal,
        intent=body.outcome, shop_id=ev.shop_id, dish_name=ev.dish_name,
        cost=ev.cost, heavy=bool(ev.heavy) or heavy, veg=veg)
    ranking.cache_invalidate(db, user_id)
    return {"commit_id": ev.id, "status": ev.status, "amount": ev.cost}


@app.post("/api/skip")
def skip(body: SkipIn, db: Session = Depends(get_db),
         user_id: str = Depends(get_current_user)):
    """Rule 9: 1st = note, 2nd = 7-day mute + why, 3rd = hide."""
    user = store.get_or_create_user(db, user_id)
    rec = store.record_skip(db, user, body.shop_id, body.reason)
    now = store.now_ist()
    meal, _, meal_dt = resolve_meal_slot(now)
    # Shop-level skip: no dish is named, so heavy/veg stay unknown
    # (False) rather than guessed.
    store.log_learning_event(
        db, user_id, meal_dt, kind="skip", meal=meal, shop_id=body.shop_id)
    ranking.cache_invalidate(db, user_id)
    out = {"shop_id": body.shop_id, "skip_count": rec.count,
           "muted_until": rec.muted_until, "hidden": bool(rec.hidden)}
    if rec.count == 2:
        out["ask_why"] = True
        out["why_options"] = ["too_far", "too_costly", "didnt_like", "friends_no"]
    if body.reason:
        shop = store.shop_by_id(body.shop_id, db)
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


# ---------------------------------------------------------------- profile
def _profile_payload(user, db=None) -> dict:
    return {
        "name": user.name,
        # Display identity for the judge demo. Not stored in the
        # username column: "judge" must stay registrable by a real
        # user and must never become a password-login account.
        "username": "judge" if user.id == USER_ID else user.username,
        "weekly_allowance": user.weekly_allowance,
        "veg": bool(user.veg),
        "no_deep_fried": bool(user.no_deep_fried),
        "high_protein": bool(user.high_protein),
        "heavy_frequency": user.heavy_frequency,
        # Seed timetable prefilled; the user's saved dishes overlay it.
        "mess_menu": store.merged_mess_menu(user, db),
        "mess_menu_custom": bool(store.saved_mess_menu(user)),
    }


@app.get("/api/profile")
def get_profile(db: Session = Depends(get_db),
                user_id: str = Depends(get_current_user)):
    user = store.get_or_create_user(db, user_id)
    return _profile_payload(user, db)


@app.put("/api/profile")
def put_profile(body: ProfileIn, db: Session = Depends(get_db),
                user_id: str = Depends(get_current_user)):
    user = store.get_or_create_user(db, user_id)
    updates = body.model_dump(exclude_unset=True)
    if updates.get("name") is not None:
        name = updates["name"].strip()[:80]
        if name:
            user.name = name
    for field in ("weekly_allowance", "veg", "no_deep_fried",
                  "high_protein", "heavy_frequency"):
        if updates.get(field) is not None:
            setattr(user, field, updates[field])
    db.commit()
    return _profile_payload(user, db)


@app.put("/api/profile/mess-menu")
def put_mess_menu(body: MessMenuIn, db: Session = Depends(get_db),
                  user_id: str = Depends(get_current_user)):
    user = store.get_or_create_user(db, user_id)
    store.save_mess_menu(db, user, body.mess_menu)
    return {"ok": True, "mess_menu": store.merged_mess_menu(user, db)}


# ---------------------------------------------------------------- learned
@app.get("/api/profile/learned")
def get_learned(db: Session = Depends(get_db),
                user_id: str = Depends(get_current_user)):
    """Everything the app has learned about this user, inspectable:
    patterns mined fresh from the event log, plus the stored LLM
    memory report (refreshed lazily when enough new events exist)."""
    user = store.get_or_create_user(db, user_id)
    _maybe_refresh_memory(db, user)
    now = store.now_ist()
    memory = _memory_row(db, user_id)
    return {
        "patterns": store.learned_patterns(db, user, now),
        "memory_report": memory.report_text if memory else None,
        "memory_updated_at": memory.updated_at if memory else None,
        "event_count": (db.query(store.LearningEvent)
                        .filter_by(user_id=user_id).count()),
    }


@app.delete("/api/profile/learned")
def delete_learned(db: Session = Depends(get_db),
                   user_id: str = Depends(get_current_user)):
    """Forget everything learned: events + memory report. Meal events
    and budget are untouched — this resets learning, not the week."""
    store.get_or_create_user(db, user_id)
    db.query(store.LearningEvent).filter_by(user_id=user_id).delete()
    db.query(store.UserMemory).filter_by(user_id=user_id).delete()
    db.commit()
    return {"ok": True}


@app.post("/api/profile/learned/demo-seed")
def demo_seed_learned(db: Session = Depends(get_db),
                      user_id: str = Depends(get_current_user)):
    """DEMO ONLY: simulate the past three Wednesday lunches — each
    week the user asked the chat for a quicker option and committed
    to the quickest shop — so the learned Wednesday-lunch pattern can
    be shown without waiting three weeks. Events use the normal
    kinds/intents (the miner must treat them as real signals), so
    idempotence is guarded by counting existing Wednesday-lunch
    faster chats instead of a marker kind."""
    user = store.get_or_create_user(db, user_id)
    now = store.now_ist()
    existing = (db.query(store.LearningEvent)
                .filter_by(user_id=user_id, kind="chat", intent="faster",
                           weekday=2, meal="lunch").count())
    if existing >= 3:
        return {"ok": True, "seeded": 0,
                "patterns": store.learned_patterns(db, user, now)}
    # Quickest lunch shop in the real catalog (walk <= 5 if one exists).
    lunch_shops = [s for s in store.catalog_from_db(db) if s.get("menu", {}).get("lunch")]
    shop = min(lunch_shops, key=lambda s: s["walk_mins"])
    dish = min(shop["menu"]["lunch"], key=lambda d: d["price"])
    # Most recent Wednesday strictly before today, then the two before.
    days_back = (now.weekday() - 2) % 7 or 7
    seeded = 0
    for weeks_ago in (0, 1, 2):
        wed = (now - timedelta(days=days_back + 7 * weeks_ago)).replace(
            hour=13, minute=0, second=0, microsecond=0)
        store.log_learning_event(
            db, user_id, wed, kind="chat", meal="lunch", intent="faster",
            shop_id=shop["id"], dish_name=dish["name"],
            cost=int(dish["price"]), travel_mins=shop["walk_mins"],
            heavy=bool(dish.get("heavy")), veg=bool(dish.get("veg")))
        store.log_learning_event(
            db, user_id, wed, kind="commit", meal="lunch",
            shop_id=shop["id"], dish_name=dish["name"],
            cost=int(dish["price"]), travel_mins=shop["walk_mins"],
            heavy=bool(dish.get("heavy")), veg=bool(dish.get("veg")))
        seeded += 2
    return {"ok": True, "seeded": seeded,
            "patterns": store.learned_patterns(db, user, now)}


@app.get("/api/squad")
def get_squad(db: Session = Depends(get_db),
              user_id: str = Depends(get_current_user)):
    store.get_or_create_user(db, user_id)
    return store.squad_dicts(db, user_id, store.now_ist())


@app.post("/api/squad/friend")
def add_friend(body: FriendIn, db: Session = Depends(get_db),
               user_id: str = Depends(get_current_user)):
    """Add a real registered user to the squad by username. Their cap
    and veg flags are then read live from their own week/profile."""
    store.get_or_create_user(db, user_id)
    identifier = (body.username or body.email or "").strip()
    friend = store.user_by_username(db, identifier) if identifier else None
    if not friend and "@" in identifier:
        # Legacy email key for pre-username accounts.
        friend = (db.query(store.User)
                  .filter(func.lower(store.User.email)
                          == identifier.lower()).first())
    if not friend:
        raise HTTPException(404, "No MessMind account with that username")
    if friend.id == user_id:
        raise HTTPException(400, "You cannot add yourself")
    if db.query(store.SquadMember).filter_by(
            user_id=user_id, friend_user_id=friend.id).first():
        raise HTTPException(400, "Already in your squad")
    now = store.now_ist()
    member = store.SquadMember(
        user_id=user_id, friend_user_id=friend.id,
        name=friend.name or friend.username,
        cap=store.live_cap_for(db, friend, now),
        source="live", set_days_ago=0,
        veg=bool(friend.veg), no_deep_fried=bool(friend.no_deep_fried))
    db.add(member)
    db.commit()
    db.refresh(member)
    return store.squad_member_dict(db, member, now)


@app.delete("/api/squad/{member_id}")
def delete_squad_member(member_id: int, db: Session = Depends(get_db),
                        user_id: str = Depends(get_current_user)):
    member = db.query(store.SquadMember).filter_by(
        id=member_id, user_id=user_id).first()
    if not member:
        raise HTTPException(404, "No such squad member")
    db.delete(member)
    db.commit()
    return {"ok": True}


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


_USERNAME_RE = re.compile(r"^[A-Za-z0-9_.]{3,30}$")


def _user_payload(user) -> dict:
    return {"id": user.id, "username": user.username, "name": user.name}


@app.post("/api/auth/register")
def register(body: RegisterIn, db: Session = Depends(get_db)):
    """Create an account: username + password, no verification.
    The demo user keeps working without one."""
    username = body.username.strip()
    if not _USERNAME_RE.match(username):
        raise HTTPException(
            422, "Username must be 3-30 characters: letters, numbers, "
                 "underscore or dot")
    if len(body.password) < 6:
        raise HTTPException(422, "Password must be at least 6 characters")
    if store.user_by_username(db, username):
        raise HTTPException(409, "That username is taken")
    name = (body.name or "").strip()[:80] or username
    user = store.User(id=secrets.token_hex(8), username=username,
                      password_hash=store.hash_password(body.password),
                      name=name)
    db.add(user)
    try:
        db.commit()
    except IntegrityError:  # same username raced past the check above
        db.rollback()
        raise HTTPException(409, "That username is taken")
    # Empty squad at birth: friends join by registered username only.
    token = store.create_token(db, user.id)
    return {"token": token, "user": _user_payload(user)}


@app.post("/api/auth/login")
def login(body: LoginIn, db: Session = Depends(get_db)):
    user = store.user_by_username(db, body.username)
    if not user or not store.verify_password(body.password,
                                             user.password_hash):
        raise HTTPException(401, "Wrong username or password")
    token = store.create_token(db, user.id)
    return {"token": token, "user": _user_payload(user)}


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
        # First demo access seeds the judge history.
        user = store.get_or_create_user(db, USER_ID)
        return {"id": USER_ID, "username": "judge",
                "name": user.name, "demo": True}
    _, _, raw = authorization.partition(" ")
    user = store.user_for_token(db, raw) if raw else None
    if not user:
        raise HTTPException(401, "invalid or expired token")
    return {**_user_payload(user), "demo": False}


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
