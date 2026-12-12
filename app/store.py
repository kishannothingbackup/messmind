"""MessMind state store.

SQLAlchemy over DATABASE_URL (Postgres on Neon in production) with a
SQLite file fallback for local dev. Serverless-safe: NullPool for
Postgres so no connection is held between invocations.

State is event-shaped: money comes from meal events (committed vs
confirmed), skips from skip records, habits are seeded facts the LLM
layer will eventually refresh. The engine always receives a plain
snapshot dict — it never touches the database.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from datetime import date, datetime, timedelta

from sqlalchemy import (Boolean, Column, DateTime, ForeignKey, Integer,
                        String, Text, create_engine, func, text)
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy.pool import NullPool

from . import seed_data

# Must match engine.SKIP_MUTE_DAYS — one rule, one number, two files.
SKIP_MUTE_DAYS = 7

Base = declarative_base()


class User(Base):
    __tablename__ = "users"
    id = Column(String, primary_key=True)          # e.g. "demo", or uuid for accounts
    # Legacy email accounts keep their row/data; new accounts are
    # username + password only, no email/phone verification.
    email = Column(String, nullable=True, unique=True)
    username = Column(String, nullable=True, unique=True)
    password_hash = Column(String, nullable=True)  # "salt$pbkdf2-sha256"; demo user has none
    name = Column(String, default="Kishan")
    weekly_allowance = Column(Integer, default=1000)
    veg = Column(Boolean, default=False)
    no_deep_fried = Column(Boolean, default=False)
    high_protein = Column(Boolean, default=False)
    heavy_frequency = Column(String, default="sometimes")
    week_start = Column(String, default="2026-12-14")  # Monday, ISO date
    next_class_at = Column(String, nullable=True)       # ISO datetime
    eating_mins = Column(Integer, default=15)
    # The user's own hostel mess menu as JSON:
    # {"0".."6": {"breakfast"|"lunch"|"dinner": dish name}} (0=Monday).
    # NULL = never saved; seed timetable stands in.
    mess_menu = Column(Text, nullable=True)


class SessionToken(Base):
    """Opaque login token: the raw token is shown once at login, only its
    sha256 lives here. No JWT secret to manage, nothing to sign. A token
    is a bearer credential for one account, expiring after 30 days."""
    __tablename__ = "session_tokens"
    token_hash = Column(String, primary_key=True)
    user_id = Column(String, ForeignKey("users.id"))
    created_at = Column(String)
    expires_at = Column(String)                    # ISO datetime


class MealEvent(Base):
    __tablename__ = "meal_events"
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String, ForeignKey("users.id"))
    ts = Column(String)                            # ISO datetime
    meal = Column(String)                          # breakfast | lunch | dinner
    shop_id = Column(String)
    dish_id = Column(String)
    dish_name = Column(String)
    cost = Column(Integer)
    heavy = Column(Boolean, default=False)
    # committed (tapped "Going here", money provisionally out) ->
    # confirmed (lazy check-in said yes) | reversed ("Ate mess" / adjusted)
    status = Column(String, default="committed")


class SkipRecord(Base):
    __tablename__ = "skip_records"
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String, ForeignKey("users.id"))
    shop_id = Column(String)
    count = Column(Integer, default=0)
    muted_until = Column(String, nullable=True)    # ISO date
    hidden = Column(Boolean, default=False)
    last_reason = Column(String, nullable=True)


class SquadMember(Base):
    __tablename__ = "squad_members"
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String, ForeignKey("users.id"))
    name = Column(String)
    cap = Column(Integer)
    source = Column(String, default="dated")       # live | dated
    set_days_ago = Column(Integer, default=0)
    veg = Column(Boolean, default=False)
    no_deep_fried = Column(Boolean, default=False)
    # Set when this member is a real registered user added by username.
    # Linked members' cap/veg flags are read live from that user's
    # week/profile; the stored cap/veg above are only a fallback.
    friend_user_id = Column(String, nullable=True)


class BlindSession(Base):
    __tablename__ = "blind_sessions"
    id = Column(String, primary_key=True)          # short code
    user_id = Column(String, ForeignKey("users.id"))
    anon_min_cap = Column(Integer)
    anon_veg = Column(Boolean, default=False)
    anon_no_deep_fried = Column(Boolean, default=False)
    active = Column(Boolean, default=True)
    created_at = Column(String)


class Ping(Base):
    __tablename__ = "pings"
    id = Column(Integer, primary_key=True, autoincrement=True)
    shop_id = Column(String)
    status = Column(String)                        # open | closed | crowded
    mins_ago = Column(Integer, default=0)
    created_at = Column(String)


class DecisionLog(Base):
    __tablename__ = "decision_log"
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String)
    ts = Column(String)
    scenario = Column(String, nullable=True)
    decision_json = Column(Text)


class LearningEvent(Base):
    """One meaningful thing the user did, for Learn & Adapt mining.

    kind: commit | skip | checkin | chat. intent is set for chat
    (the executed intent) and checkin (the outcome). travel_mins is
    the shop's walk time (mess = 2); heavy/veg are the dish's tags
    where a dish is known. Written best-effort: logging must never
    break the request that produced the event."""
    __tablename__ = "learning_events"
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String, ForeignKey("users.id"))
    ts = Column(String)                            # ISO datetime (IST)
    weekday = Column(Integer)                      # 0=Monday
    meal = Column(String)                          # breakfast | lunch | dinner
    kind = Column(String)
    intent = Column(String, nullable=True)
    shop_id = Column(String, nullable=True)
    dish_name = Column(String, nullable=True)
    cost = Column(Integer, nullable=True)
    travel_mins = Column(Integer, nullable=True)
    heavy = Column(Boolean, default=False)
    veg = Column(Boolean, default=False)


class RankingCache(Base):
    """One validated LLM ranking, cached so reloads do not re-call
    the model. Keyed by a hash of user/date/meal/candidate-set/
    history/context (app/ranking.py); short TTL; only validated AI
    rankings are stored, never fallbacks. Invalidated on commit,
    skip, chat intent and profile changes."""
    __tablename__ = "ranking_cache"
    cache_key = Column(String, primary_key=True)
    user_id = Column(String, ForeignKey("users.id"))
    ranking_json = Column(Text)
    created_at = Column(String)                    # ISO datetime (IST)


class UserMemory(Base):
    """LLM-written memory report, derived only from mined patterns and
    recent events. One row per user; refreshed lazily, never fabricated
    when the model is down (the old row stands)."""
    __tablename__ = "user_memory"
    user_id = Column(String, ForeignKey("users.id"), primary_key=True)
    report_text = Column(Text)
    patterns_json = Column(Text)
    event_count = Column(Integer, default=0)
    updated_at = Column(String)


def _database_url() -> str:
    # strip(): a copy-pasted connection string often carries a trailing
    # space/newline, which breaks libpq parsing entirely.
    url = os.environ.get("DATABASE_URL", "").strip()
    if url:
        # SQLAlchemy 2.1 changed the bare postgresql:// dialect from
        # psycopg2 to psycopg (v3), which we do not install. Pin the
        # driver explicitly so a resolver upgrade cannot break the store.
        if url.startswith("postgresql://"):
            url = "postgresql+psycopg2://" + url[len("postgresql://"):]
        return url
    return "sqlite:///./messmind.db"


def now_ist() -> datetime:
    """All product clocks are Asia/Kolkata — the server's own timezone
    is irrelevant (Vercel runs UTC). Naive IST datetime throughout."""
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo("Asia/Kolkata")).replace(tzinfo=None)


def parse_at(value: str) -> datetime:
    """Parse a user-supplied `at` datetime into naive IST.

    The calendar picker sends UTC ISO ("2026-12-13T09:20:00Z" for
    2:50 pm IST); keeping that wall time made 2:50 pm resolve to
    breakfast. Tz-aware input is converted to Asia/Kolkata and the
    tzinfo dropped (the rest of the codebase is naive IST); naive
    input is assumed to already be IST. Python 3.11+ fromisoformat
    accepts the trailing "Z"."""
    from zoneinfo import ZoneInfo
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is not None:
        dt = dt.astimezone(ZoneInfo("Asia/Kolkata")).replace(tzinfo=None)
    return dt


def get_engine():
    url = _database_url()
    kwargs: dict = {}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
    else:
        kwargs["poolclass"] = NullPool
    return create_engine(url, **kwargs)


_engine = None
_Session = None


def session():
    global _engine, _Session
    if _Session is None:
        # Build into locals and only publish the globals once every
        # step has succeeded. If create_all/migrations raise (e.g. a
        # transient Neon failure while creating a new table), the
        # globals stay None, the original exception propagates (so
        # /api/health shows the real error), and the next call in
        # this warm instance retries init instead of failing forever
        # with "'NoneType' object is not callable".
        engine = get_engine()
        try:
            Base.metadata.create_all(engine)
            _ensure_auth_columns(engine)
            session_factory = sessionmaker(bind=engine)
        except Exception:
            engine.dispose()
            raise
        _engine = engine
        _Session = session_factory
    return _Session()


def _ensure_auth_columns(engine):
    """create_all never adds columns to an existing table, and the users
    table predates auth. Add the new columns when they are missing.
    Inspector-based, so it works on Postgres and SQLite alike; the
    try/except covers two serverless invocations racing the same ALTER."""
    from sqlalchemy import inspect
    # (table, column, type) — tables that predate a column gain it here.
    additions = (("users", "email", "VARCHAR"),
                 ("users", "username", "VARCHAR"),
                 ("users", "password_hash", "VARCHAR"),
                 ("users", "mess_menu", "TEXT"),
                 ("squad_members", "friend_user_id", "VARCHAR"))
    existing = {table: {c["name"] for c in inspect(engine).get_columns(table)}
                for table in {t for t, _, _ in additions}}
    for table, name, col_type in additions:
        if name in existing[table]:
            continue
        try:
            with engine.begin() as conn:
                conn.execute(text(
                    f"ALTER TABLE {table} ADD COLUMN {name} {col_type}"))
        except Exception as exc:  # noqa: BLE001 - duplicate-column race only
            if "already exists" not in str(exc) and "duplicate column" not in str(exc):
                raise


# ---------------------------------------------------------------- auth
_PBKDF2_ITERATIONS = 200_000
_TOKEN_TTL_DAYS = 30


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(),
                             _PBKDF2_ITERATIONS)
    return f"{salt}${dk.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored or "$" not in stored:
        return False
    salt, want = stored.split("$", 1)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(),
                             _PBKDF2_ITERATIONS)
    return hmac.compare_digest(dk.hex(), want)


def create_token(db, user_id: str) -> str:
    raw = secrets.token_urlsafe(32)
    now = now_ist()
    db.add(SessionToken(
        token_hash=hashlib.sha256(raw.encode()).hexdigest(),
        user_id=user_id, created_at=now.isoformat(),
        expires_at=(now + timedelta(days=_TOKEN_TTL_DAYS)).isoformat()))
    db.commit()
    return raw


def user_for_token(db, raw: str):
    token_hash = hashlib.sha256(raw.encode()).hexdigest()
    tok = db.query(SessionToken).filter_by(token_hash=token_hash).first()
    if not tok:
        return None
    if tok.expires_at and datetime.fromisoformat(tok.expires_at) < now_ist():
        db.delete(tok)
        db.commit()
        return None
    return db.query(User).filter_by(id=tok.user_id).first()


def user_by_username(db, username: str):
    """Case-insensitive username lookup; usernames are stored as given
    at sign-up, uniqueness is enforced case-insensitively in code."""
    return (db.query(User)
            .filter(func.lower(User.username) == username.strip().lower())
            .first())


def revoke_token(db, raw: str) -> None:
    token_hash = hashlib.sha256(raw.encode()).hexdigest()
    db.query(SessionToken).filter_by(token_hash=token_hash).delete()
    db.commit()


# ---------------------------------------------------------------- helpers
def get_or_create_user(db, user_id: str = "demo") -> User:
    user = db.query(User).filter_by(id=user_id).first()
    if not user:
        # No seeded squad: friends are real people the user adds by
        # registered username (scenario squads live in seed_data only).
        user = User(id=user_id)
        db.add(user)
        db.commit()
    return user


# ---------------------------------------------------------------- mess menu
MEALS = ("breakfast", "lunch", "dinner")
MESS_DISH_MAX_LEN = 120


def seed_mess_menu() -> dict:
    """The seed timetable as the API shape: {"0".."6": {meal: dish name}},
    "" where the mess serves nothing (e.g. Sunday dinner)."""
    out = {}
    for weekday in range(7):
        day = seed_data.MESS_TIMETABLE.get(weekday, {})
        cells = {}
        for meal in MEALS:
            dishes = day.get(meal) or []
            cells[meal] = dishes[0]["name"] if dishes else ""
        out[str(weekday)] = cells
    return out


def clean_mess_menu(raw) -> dict:
    """Sanitise a mess-menu payload: known days/meals only, string values
    only, trimmed and length-capped. Anything else is dropped, never
    guessed at."""
    out: dict = {}
    if not isinstance(raw, dict):
        return out
    for weekday in range(7):
        day = raw.get(str(weekday))
        if not isinstance(day, dict):
            continue
        cells = {}
        for meal in MEALS:
            value = day.get(meal)
            if isinstance(value, str):
                cells[meal] = value.strip()[:MESS_DISH_MAX_LEN]
        if cells:
            out[str(weekday)] = cells
    return out


def saved_mess_menu(user: User) -> dict:
    """The user's saved menu (cleaned), or {} if they never saved one."""
    if not user.mess_menu:
        return {}
    try:
        return clean_mess_menu(json.loads(user.mess_menu))
    except (ValueError, TypeError):
        return {}


def merged_mess_menu(user: User) -> dict:
    """Seed menu with the user's saved dishes overlaid. A saved empty
    string means 'not set', so the seed dish shows through — the same
    fallback the engine uses."""
    merged = seed_mess_menu()
    for day, cells in saved_mess_menu(user).items():
        for meal, dish in cells.items():
            if dish:
                merged[day][meal] = dish
    return merged


def save_mess_menu(db, user: User, menu: dict) -> dict:
    """Persist a cleaned menu dict on the user. Returns what was saved."""
    cleaned = clean_mess_menu(menu)
    user.mess_menu = json.dumps(cleaned)
    db.commit()
    return cleaned


def custom_mess_dish(user: User, weekday: int, meal: str) -> str | None:
    """The user's own dish for that weekday+meal, or None to use seed."""
    dish = saved_mess_menu(user).get(str(weekday), {}).get(meal, "")
    return dish or None


def _week_bounds(user: User, now: datetime):
    """(effective week start, days_left) for the week containing `now`.

    The stored week_start is an anchor, not necessarily the current
    week: the column default is a fixed Monday, and the calendar
    picker can ask about past/future days. Align 7-day cycles to the
    anchor so `now` always lands inside its week — picking a day
    next week shows that fresh week, picking before the anchor shows
    the prior cycle — and clamp days_left to 1..7 (a future anchor
    once produced "₹1000 for 8 days")."""
    anchor = date.fromisoformat(user.week_start)
    offset = (now.date() - anchor).days
    start = anchor + timedelta(days=7 * (offset // 7))
    days_left = min(7, max(1, 7 - (now.date() - start).days))
    return start, days_left


def week_numbers(db, user: User, now: datetime):
    """Confirmed / unconfirmed spend this week, from meal events."""
    start, days_left = _week_bounds(user, now)
    events = db.query(MealEvent).filter_by(user_id=user.id).all()
    # Spend from the effective cycle start onward: a future-week pick
    # starts fresh (earlier cycles excluded), while future-dated
    # commits (seeded demo state) still count, as before.
    confirmed = sum(e.cost for e in events
                    if e.status == "confirmed" and
                    datetime.fromisoformat(e.ts).date() >= start)
    unconfirmed = sum(e.cost for e in events
                      if e.status == "committed" and
                      datetime.fromisoformat(e.ts).date() >= start)
    return {"confirmed_spent": confirmed, "unconfirmed": unconfirmed,
            "days_left": days_left, "week_start": start.isoformat()}


# ---------------------------------------------------------------- squad
def live_cap_for(db, friend: User, now: datetime) -> int:
    """A linked friend's cap for the current meal, from their own week
    with the engine's exact maths (safe today minus later-meal
    reserve, using their habits incl. learned dinner-out). Floor 0."""
    from .engine import meal_cap_numbers, resolve_meal
    wn = week_numbers(db, friend, now)
    money_left = (friend.weekly_allowance - wn["confirmed_spent"]
                  - wn["unconfirmed"])
    meal, _ = resolve_meal(now)
    try:
        habits = _habits_with_learned(learned_patterns(db, friend, now))
    except Exception:  # noqa: BLE001 - seed habits are a fine fallback
        habits = seed_data.WEEKDAY_HABITS
    return meal_cap_numbers(money_left, wn["days_left"], now, meal,
                            habits, weekly_pool=True)["meal_cap"]


def squad_member_dict(db, member: SquadMember, now: datetime) -> dict:
    """API/snapshot shape for one member. Linked members read cap and
    veg flags live from the friend; if the friend account is gone,
    fall back to the stored values and report linked=False."""
    friend = (db.query(User).filter_by(id=member.friend_user_id).first()
              if member.friend_user_id else None)
    if friend:
        return {"id": member.id, "name": member.name,
                "username": friend.username,
                "cap": live_cap_for(db, friend, now),
                "source": "live", "set_days_ago": 0,
                "veg": bool(friend.veg),
                "no_deep_fried": bool(friend.no_deep_fried),
                "linked": True}
    return {"id": member.id, "name": member.name, "username": None,
            "cap": member.cap, "source": member.source,
            "set_days_ago": member.set_days_ago,
            "veg": bool(member.veg),
            "no_deep_fried": bool(member.no_deep_fried),
            "linked": False}


def squad_dicts(db, user_id: str, now: datetime) -> list[dict]:
    return [squad_member_dict(db, m, now)
            for m in db.query(SquadMember).filter_by(user_id=user_id)
            .order_by(SquadMember.id).all()]


def recent_history(db, user: User, now: datetime, days: int = 7):
    cutoff = (now - timedelta(days=days)).date()
    events = db.query(MealEvent).filter_by(user_id=user.id).all()
    out = []
    for e in events:
        d = datetime.fromisoformat(e.ts).date()
        if d >= cutoff and e.status in ("confirmed", "committed"):
            out.append({"date": d.isoformat(), "meal": e.meal, "heavy": bool(e.heavy),
                        "cost": e.cost, "shop_id": e.shop_id,
                        "dish": e.dish_name})
    return out


def build_snapshot(db, user: User, now: datetime, scenario: dict | None = None) -> dict:
    """Assemble the plain dict the engine consumes.

    With a scenario, state comes from the seeded demo state instead of
    the database (the context-shift simulator). Without one, from live DB.
    """
    if scenario:
        week_start = date.fromisoformat(scenario["week_start"])
        days_left = min(7, max(1, 7 - (now.date() - week_start).days))
        mess_dishes = seed_data.MESS_TIMETABLE.get(now.weekday(), {}).get(
            _meal_for(now), [])
        return {
            "now": now.isoformat(),
            "user": {"weekly_allowance": scenario["weekly_allowance"],
                     "veg": False, "no_deep_fried": False, "high_protein": False,
                     "next_class_at": scenario.get("next_class_at"),
                     "eating_mins": 15},
            "week": {"weekly_allowance": scenario["weekly_allowance"],
                     "confirmed_spent": scenario["confirmed_spent"],
                     "unconfirmed": sum(c["amount"] for c in scenario.get("pending_commits", [])),
                     "days_left": days_left},
            "history": scenario.get("history", []),
            "mess": {"available": bool(mess_dishes), "dishes": mess_dishes},
            "squad": scenario.get("squad", []),
            "blind": None,
            "catalog": seed_data.EATERIES,
            "pings": scenario.get("pings", {}),
            "habits": seed_data.WEEKDAY_HABITS,
            "skips": {},
            # Scenarios are fixed demo states; learned patterns would
            # make benchmark numbers depend on whoever ran it last.
            "learned": [],
            # Scenarios keep the legacy daily-cap maths so their
            # published numbers (Monday cap Rs.7 etc.) never move;
            # weekly-pool budget is for live users only.
            "weekly_pool": False,
        }

    wn = week_numbers(db, user, now)
    from .engine import resolve_meal
    meal, _ = resolve_meal(now)
    mess_dishes = seed_data.MESS_TIMETABLE.get(now.weekday(), {}).get(meal, [])
    custom_dish = custom_mess_dish(user, now.weekday(), meal)
    if custom_dish:
        # The user's own menu beats the seed timetable for this cell.
        mess_dishes = [{"name": custom_dish, "veg": True,
                        "fried": False, "heavy": False}]
    skips = {}
    for s in db.query(SkipRecord).filter_by(user_id=user.id).all():
        skips[s.shop_id] = {"count": s.count, "muted_until": s.muted_until,
                            "hidden": bool(s.hidden), "last_reason": s.last_reason}
    pings = {}
    for p in db.query(Ping).all():
        pings[p.shop_id] = {"status": p.status, "mins_ago": p.mins_ago}
    blind = db.query(BlindSession).filter_by(user_id=user.id, active=True).first()
    # Learn & Adapt: mine this user's history fresh for this request.
    # A mining failure must not break the decision — fall back to no
    # learned patterns, which is exactly the pre-learning behaviour.
    try:
        learned = learned_patterns(db, user, now)
    except Exception:  # noqa: BLE001
        learned = []
    return {
        "now": now.isoformat(),
        "user": {"weekly_allowance": user.weekly_allowance, "veg": bool(user.veg),
                 "no_deep_fried": bool(user.no_deep_fried),
                 "high_protein": bool(user.high_protein),
                 "next_class_at": user.next_class_at, "eating_mins": user.eating_mins},
        "week": {"weekly_allowance": user.weekly_allowance,
                 "confirmed_spent": wn["confirmed_spent"],
                 "unconfirmed": wn["unconfirmed"], "days_left": wn["days_left"]},
        "history": recent_history(db, user, now),
        "mess": {"available": bool(mess_dishes), "dishes": mess_dishes},
        # Linked friends contribute their live cap + current flags;
        # empty squad -> engine caps at the user's own meal cap.
        "squad": squad_dicts(db, user.id, now),
        "blind": ({"active": True, "anon_min_cap": blind.anon_min_cap,
                   "anon_veg": bool(blind.anon_veg),
                   "anon_no_deep_fried": bool(blind.anon_no_deep_fried)}
                  if blind else None),
        "catalog": seed_data.EATERIES,
        "pings": pings,
        # Learned dinner-out habits override the seeded reserve for
        # that weekday; everything else keeps the seed.
        "habits": _habits_with_learned(learned),
        "skips": skips,
        "learned": learned,
        # Live users get the weekly-pool budget: unspent money rolls
        # forward visibly, reserves scale, cap can borrow headroom.
        "weekly_pool": True,
    }


def _meal_for(now: datetime) -> str:
    from .engine import resolve_meal
    meal, _ = resolve_meal(now)
    return meal


# ---------------------------------------------------------------- learning
def shop_by_id(shop_id: str | None) -> dict | None:
    for shop in seed_data.EATERIES:
        if shop["id"] == shop_id:
            return shop
    return None


def shop_travel_mins(shop_id: str | None) -> int | None:
    """Walk time for a shop; the mess is a 2-minute walk by definition."""
    if shop_id == "mess":
        return 2
    shop = shop_by_id(shop_id)
    return shop["walk_mins"] if shop else None


def dish_tags(shop_id: str | None, dish_name: str | None) -> tuple[bool, bool]:
    """(heavy, veg) for a dish by shop + name, searching every meal.
    Unknown dish -> (False, False): tags are never guessed."""
    shop = shop_by_id(shop_id)
    if not shop or not dish_name:
        return False, False
    for dishes in shop.get("menu", {}).values():
        for dish in dishes:
            if dish["name"] == dish_name:
                return bool(dish.get("heavy")), bool(dish.get("veg"))
    return False, False


def log_learning_event(db, user_id: str, now: datetime, kind: str,
                       meal: str, intent: str | None = None,
                       shop_id: str | None = None,
                       dish_name: str | None = None,
                       cost: int | None = None,
                       travel_mins: int | None = None,
                       heavy: bool = False, veg: bool = False) -> None:
    """Best-effort event write. Any failure rolls back this write only
    and is swallowed — learning must never break the main request."""
    try:
        if travel_mins is None:
            travel_mins = shop_travel_mins(shop_id)
        db.add(LearningEvent(
            user_id=user_id, ts=now.isoformat(), weekday=now.weekday(),
            meal=meal, kind=kind, intent=intent, shop_id=shop_id,
            dish_name=dish_name, cost=cost, travel_mins=travel_mins,
            heavy=bool(heavy), veg=bool(veg)))
        db.commit()
    except Exception:  # noqa: BLE001 - logging is never load-bearing
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass


def learning_event_dicts(db, user_id: str) -> list[dict]:
    """All of a user's learning events as miner-ready dicts, oldest
    first, with shop_name enriched from the catalog for notes."""
    rows = (db.query(LearningEvent).filter_by(user_id=user_id)
            .order_by(LearningEvent.id).all())
    out = []
    for e in rows:
        shop = shop_by_id(e.shop_id)
        out.append({
            "ts": e.ts, "weekday": e.weekday, "meal": e.meal,
            "kind": e.kind, "intent": e.intent, "shop_id": e.shop_id,
            "shop_name": shop["name"] if shop else e.shop_id,
            "dish_name": e.dish_name, "cost": e.cost,
            "travel_mins": e.travel_mins,
            "heavy": bool(e.heavy), "veg": bool(e.veg),
        })
    return out


def learned_patterns(db, user: User, now: datetime) -> list[dict]:
    from . import learning
    return learning.mine_patterns(learning_event_dicts(db, user.id), now,
                                  user_veg=bool(user.veg))


def _habits_with_learned(patterns: list[dict]) -> dict:
    """Seed weekday habits, with any learned dinner-out habit replacing
    that weekday's dinner reserve. Always a copy — the seed dict is
    shared module state and must never be mutated."""
    habits = {day: dict(h) for day, h in seed_data.WEEKDAY_HABITS.items()}
    day_names = ("monday", "tuesday", "wednesday", "thursday",
                 "friday", "saturday", "sunday")
    for p in patterns:
        if p["kind"] == "dinner_out_habit" and p.get("weekday") is not None:
            day = habits[day_names[p["weekday"]]]
            day["dinner_out"] = True
            day["dinner_typical"] = int(p.get("typical_cost") or 0)
    return habits


# ---------------------------------------------------------------- state ops
def commit_meal(db, user: User, now: datetime, shop_id: str, dish_id: str,
                dish_name: str, cost: int, heavy: bool, meal: str) -> MealEvent:
    ev = MealEvent(user_id=user.id, ts=now.isoformat(), meal=meal,
                   shop_id=shop_id, dish_id=dish_id, dish_name=dish_name,
                   cost=cost, heavy=heavy, status="committed")
    db.add(ev)
    db.commit()
    return ev


def check_in(db, user: User, commit_id: int, outcome: str, amount: int | None = None):
    """outcome: confirmed | ate_mess | adjusted. Returns the event or None."""
    ev = db.query(MealEvent).filter_by(id=commit_id, user_id=user.id).first()
    if not ev or ev.status != "committed":
        return None
    if outcome == "confirmed":
        ev.status = "confirmed"
    elif outcome == "ate_mess":
        ev.status = "reversed"   # provisional deduction is undone
    elif outcome == "adjusted":
        ev.status = "confirmed"
        if amount is not None:
            ev.cost = int(amount)
    else:
        return None
    db.commit()
    return ev


def record_skip(db, user: User, shop_id: str, reason: str | None = None,
                now: datetime | None = None):
    """Rule 9: 1st skip = note, 2nd = 7-day mute (+ why), 3rd = hide."""
    now = now or now_ist()
    rec = db.query(SkipRecord).filter_by(user_id=user.id, shop_id=shop_id).first()
    if not rec:
        rec = SkipRecord(user_id=user.id, shop_id=shop_id, count=0)
        db.add(rec)
    rec.count += 1
    if reason:
        rec.last_reason = reason
    if rec.count == 2:
        rec.muted_until = (now.date() + timedelta(days=SKIP_MUTE_DAYS)).isoformat()
    if rec.count >= 3:
        rec.hidden = True
    db.commit()
    return rec


def reset_user(db, user: User):
    for model in (MealEvent, SkipRecord, SquadMember, BlindSession, DecisionLog,
                  RankingCache):
        db.query(model).filter_by(user_id=user.id).delete()
    db.query(Ping).delete()  # pings are global, per shop — no user_id
    user.weekly_allowance = 1000
    user.week_start = date.today().isoformat()
    db.commit()
    # Squad stays empty after reset — no default friends to re-seed.
