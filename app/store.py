"""MessMind state store.

SQLAlchemy over DATABASE_URL (Postgres on Neon in production) with a
SQLite file fallback for local dev. Postgres uses a small
QueuePool: Vercel (iad1) to Neon (ap-southeast-1) round trips are
~200ms+, so a fresh TLS connection per request (NullPool) cost
seconds; a warm instance reuses pooled connections instead, with
pre-ping + recycle so a connection Neon closed while the instance
froze is detected and replaced, never handed out dead.

State is event-shaped: money comes from meal events (committed vs
confirmed), skips from skip records, habits are seeded facts the LLM
layer will eventually refresh. The engine always receives a plain
snapshot dict — it never touches the database.
"""
from __future__ import annotations

import copy
import hashlib
import hmac
import json
import os
import secrets
import time
from datetime import date, datetime, timedelta

from sqlalchemy import (Boolean, Column, DateTime, ForeignKey, Integer,
                        String, Text, create_engine, func, text)
from sqlalchemy.orm import declarative_base, sessionmaker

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


class CatalogShop(Base):
    """One eatery in the DB catalog — the runtime source of truth.

    app/seed_data.py holds the verified real-world data (Google Maps
    prices, 12 Dec 2026); sync_catalog() upserts it into these tables
    on every cold start and the engine/AI read from here, never from
    the seed constants. Shops dropped from the seed (closed outlets)
    are deactivated, not deleted: meal/learning history references
    shop ids as plain strings, and keeping the row preserves the
    name/tags that history enrichment looks up, while active=False
    excludes the shop from every decision."""
    __tablename__ = "catalog_shops"
    id = Column(String, primary_key=True)
    name = Column(String)
    area = Column(String)
    walk_mins = Column(Integer)
    auto_mins = Column(Integer)
    auto_cost = Column(Integer)
    speed = Column(String)
    prep_mins = Column(Integer)
    open_json = Column(Text)       # {"lunch": [open_min, close_min], ...}
    sort_order = Column(Integer, default=0)
    active = Column(Boolean, default=True)
    updated_at = Column(String)


class CatalogItem(Base):
    """One menu dish. dish_id is globally unique in the seed."""
    __tablename__ = "catalog_items"
    dish_id = Column(String, primary_key=True)
    shop_id = Column(String, ForeignKey("catalog_shops.id"))
    meal = Column(String)          # breakfast | lunch | dinner
    name = Column(String)
    price = Column(Integer)
    veg = Column(Boolean, default=False)
    fried = Column(Boolean, default=False)
    heavy = Column(Boolean, default=False)
    protein = Column(Boolean, default=False)
    sort_order = Column(Integer, default=0)
    active = Column(Boolean, default=True)
    updated_at = Column(String)


class MessMenuDefault(Base):
    """Default hostel mess dish per weekday+meal (real Sagar menu).
    Per-user custom menus live on users.mess_menu and overlay this;
    sync never touches user rows."""
    __tablename__ = "mess_menu_defaults"
    weekday = Column(Integer, primary_key=True)   # 0=Monday
    meal = Column(String, primary_key=True)
    name = Column(String)
    veg = Column(Boolean, default=False)
    fried = Column(Boolean, default=False)
    heavy = Column(Boolean, default=False)
    active = Column(Boolean, default=True)
    updated_at = Column(String)


class CatalogSyncMeta(Base):
    """Singleton row recording the last catalog sync, so
    /api/health?catalog=1 can prove prod DB state without DB access."""
    __tablename__ = "catalog_sync_meta"
    id = Column(Integer, primary_key=True)        # always 1
    version = Column(String)       # sha256 of canonical seed catalog
    shop_count = Column(Integer)
    item_count = Column(Integer)
    mess_count = Column(Integer)
    synced_at = Column(String)     # ISO datetime (IST)
    last_result_json = Column(Text)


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
        # Small pool for warm-instance reuse (see module docstring).
        # pool_pre_ping costs one cheap round trip per checkout but
        # avoids handing out a connection Neon dropped during a
        # freeze; recycle bounds connection age the same way.
        kwargs.update(pool_size=2, max_overflow=2, pool_timeout=10,
                      pool_pre_ping=True, pool_recycle=280)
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
        # New engine (cold start / test DB switch): any catalog
        # cache belongs to the previous database. Drop it before
        # sync_catalog refreshes it from this DB.
        clear_catalog_cache()
        engine = get_engine()
        try:
            Base.metadata.create_all(engine)
            _ensure_auth_columns(engine)
            session_factory = sessionmaker(bind=engine)
            # Real verified catalog/menu into the DB before serving:
            # hash-gated, so a matching DB costs one read pass and no
            # writes. A race with another cold start inserting the
            # same rows retries once against the now-synced DB.
            from sqlalchemy.exc import IntegrityError
            for attempt in (1, 2):
                db = session_factory()
                try:
                    sync_catalog(db)
                    break
                except IntegrityError:
                    db.rollback()
                    if attempt == 2:
                        raise
                finally:
                    db.close()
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


# ---------------------------------------------------------------- catalog
# Real-data flow: seed_data.py (verified prices/menu, with provenance)
# -> sync_catalog() on cold start -> catalog_* tables in the DB
# (Neon in prod) -> build_snapshot() reads DB rows -> engine
# guardrails -> LLM ranker/chat. The AI therefore always works on
# DB data; seed constants are only the sync source and the fixed
# scenario/benchmark states (deterministic demo numbers, documented
# in README). Sync is hash-gated: when DB rows already match the
# seed exactly it writes nothing, so cold starts stay cheap.
def _canonical_catalog(shops: list[dict], mess: dict) -> dict:
    return {
        "shops": [{
            "id": s["id"], "name": s["name"], "area": s["area"],
            "walk_mins": s["walk_mins"], "auto_mins": s["auto_mins"],
            "auto_cost": s["auto_cost"], "speed": s["speed"],
            "prep_mins": s["prep_mins"],
            "open": {m: list(v) for m, v in sorted(s["open"].items())},
            "menu": {meal: [{
                "dish_id": d["dish_id"], "name": d["name"],
                "price": int(d["price"]), "veg": bool(d["veg"]),
                "fried": bool(d.get("fried")), "heavy": bool(d.get("heavy")),
                "protein": bool(d.get("protein")),
            } for d in dishes]
                for meal, dishes in sorted(s["menu"].items())},
        } for s in shops],
        "mess": {str(day): {meal: [{
            "name": d["name"], "veg": bool(d["veg"]),
            "fried": bool(d.get("fried")), "heavy": bool(d.get("heavy")),
        } for d in dishes] for meal, dishes in sorted(meals.items())}
            for day, meals in sorted(mess.items(), key=lambda kv: int(kv[0]))},
    }


def _catalog_hash(shops: list[dict], mess: dict) -> str:
    blob = json.dumps(_canonical_catalog(shops, mess),
                      sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()


def seed_catalog_hash() -> str:
    return _catalog_hash(seed_data.EATERIES, seed_data.MESS_TIMETABLE)


# In-process catalog cache. The catalog is 9 shops / ~103 items /
# 21 mess cells and changes only when sync_catalog repairs it, but
# every request used to re-read it — and learning enrichment
# re-read it once PER EVENT (74 judge-demo events = 148 queries;
# at Vercel->Neon latency that was a 40s /api/today). Now: one bulk
# load (3 queries: shops, items, mess) cached for a short TTL;
# warm requests do zero catalog queries. A direct DB price edit
# appears within the TTL (sync_catalog/catalog_status always read
# fresh and refresh the cache, so repairs are immediate).
# CATALOG_CACHE_TTL_SECS=0 disables caching (tests, debugging).
CATALOG_CACHE_TTL_SECS = float(
    os.environ.get("MESSMIND_CATALOG_CACHE_TTL", "60"))
_catalog_cache: dict | None = None


def clear_catalog_cache() -> None:
    global _catalog_cache
    _catalog_cache = None


def _bundle_from_rows(shop_rows, item_rows, mess_rows) -> dict:
    """Build active/all catalog views from already-loaded ORM rows.
    Pure in-memory assembly — no queries."""
    def items_by_shop(rows):
        out: dict[str, dict[str, list[dict]]] = {}
        for it in rows:
            out.setdefault(it.shop_id, {}).setdefault(it.meal, []).append({
                "dish_id": it.dish_id, "name": it.name,
                "price": int(it.price), "veg": bool(it.veg),
                "fried": bool(it.fried), "heavy": bool(it.heavy),
                "protein": bool(it.protein)})
        return out

    def shop_dict(row, items):
        return {
            "id": row.id, "name": row.name, "area": row.area,
            "walk_mins": row.walk_mins, "auto_mins": row.auto_mins,
            "auto_cost": row.auto_cost, "speed": row.speed,
            "prep_mins": row.prep_mins,
            "open": {m: list(v)
                     for m, v in json.loads(row.open_json).items()},
            "menu": items.get(row.id, {}),
        }

    active_items = items_by_shop([i for i in item_rows if i.active])
    all_items = items_by_shop(item_rows)
    shops = [shop_dict(r, active_items) for r in shop_rows if r.active]
    shops_all = [shop_dict(r, all_items) for r in shop_rows]
    mess: dict[int, dict[str, list[dict]]] = {}
    for row in mess_rows:
        if row.active:
            mess.setdefault(row.weekday, {})[row.meal] = [{
                "name": row.name, "veg": bool(row.veg),
                "fried": bool(row.fried), "heavy": bool(row.heavy)}]
    return {"shops": shops, "shops_all": shops_all, "mess": mess,
            "version": _catalog_hash(shops, mess)}


def _load_catalog_bundle(db) -> dict:
    """The whole catalog in exactly 3 queries, however big it grows."""
    shop_rows = (db.query(CatalogShop)
                 .order_by(CatalogShop.sort_order, CatalogShop.id).all())
    item_rows = (db.query(CatalogItem)
                 .order_by(CatalogItem.sort_order,
                           CatalogItem.dish_id).all())
    mess_rows = (db.query(MessMenuDefault)
                 .order_by(MessMenuDefault.weekday).all())
    return _bundle_from_rows(shop_rows, item_rows, mess_rows)


def _catalog_bundle(db, fresh: bool = False) -> dict:
    """Cached catalog bundle; fresh=True bypasses and refreshes the
    cache (sync/status must see real DB state, never a TTL copy)."""
    global _catalog_cache
    now = time.monotonic()
    if (not fresh and CATALOG_CACHE_TTL_SECS > 0
            and _catalog_cache is not None
            and now < _catalog_cache["expires"]):
        return _catalog_cache["bundle"]
    bundle = _load_catalog_bundle(db)
    if CATALOG_CACHE_TTL_SECS > 0:
        _catalog_cache = {
            "bundle": bundle,
            "expires": now + CATALOG_CACHE_TTL_SECS}
    else:
        _catalog_cache = None
    return bundle


def catalog_from_db(db, include_inactive: bool = False) -> list[dict]:
    """Active catalog shops in seed_data.EATERIES shape and order.
    Served from the in-process cache (deep-copied: callers may
    mutate snapshot dicts and must never corrupt the cache)."""
    bundle = _catalog_bundle(db)
    return copy.deepcopy(
        bundle["shops_all"] if include_inactive else bundle["shops"])


def mess_timetable_from_db(db) -> dict:
    """Default mess timetable in seed_data.MESS_TIMETABLE shape:
    {weekday_int: {meal: [dish]}}. Cached like the catalog."""
    return copy.deepcopy(_catalog_bundle(db)["mess"])


def sync_catalog(db, now: datetime | None = None) -> dict:
    """Idempotently sync DB catalog + mess defaults to seed_data.

    Upserts every seed shop/item/mess cell (price, name, tags, hours,
    walk all overwritten with verified values), deactivates rows no
    longer in the seed (closed Sree Aryaas / unverified Thaal style
    removals) instead of deleting them — history rows reference shop
    ids and enrichment still resolves their names, but inactive rows
    never reach a decision. User data/history is never touched.
    Hash-gated: if active DB rows already hash to the seed hash,
    nothing is written. Returns the sync result dict."""
    now = now or now_ist()
    version = seed_catalog_hash()
    meta = db.query(CatalogSyncMeta).filter_by(id=1).first()
    # Fresh bulk read (3 queries), never the TTL cache: sync is the
    # repair path and must see stale rows to fix them. This also
    # refreshes the cache, so the first request after a cold start
    # is already warm.
    bundle = _catalog_bundle(db, fresh=True)
    if (bundle["version"] == version and meta is not None
            and meta.version == version):
        return {"changed": False, "version": version,
                "shops": meta.shop_count, "items": meta.item_count,
                "mess_cells": meta.mess_count,
                "synced_at": meta.synced_at,
                "deactivated_shops": 0, "deactivated_items": 0}
    stamp = now.isoformat()
    seed_shop_ids, seed_dish_ids = set(), set()
    item_count = 0
    # Existing rows bulk-loaded once (3 queries) — the upsert below
    # must not query per shop/item/cell (that was 133 round trips
    # on a repair cold start).
    shop_rows = {r.id: r for r in db.query(CatalogShop).all()}
    item_rows = {r.dish_id: r for r in db.query(CatalogItem).all()}
    mess_rows = {(r.weekday, r.meal): r
                 for r in db.query(MessMenuDefault).all()}
    for order, s in enumerate(seed_data.EATERIES):
        seed_shop_ids.add(s["id"])
        row = shop_rows.get(s["id"])
        if row is None:
            row = CatalogShop(id=s["id"])
            db.add(row)
        row.name, row.area = s["name"], s["area"]
        row.walk_mins, row.auto_mins = s["walk_mins"], s["auto_mins"]
        row.auto_cost, row.speed = s["auto_cost"], s["speed"]
        row.prep_mins = s["prep_mins"]
        row.open_json = json.dumps(s["open"])
        row.sort_order, row.active, row.updated_at = order, True, stamp
        for meal, dishes in s["menu"].items():
            for i, d in enumerate(dishes):
                seed_dish_ids.add(d["dish_id"])
                item_count += 1
                it = item_rows.get(d["dish_id"])
                if it is None:
                    it = CatalogItem(dish_id=d["dish_id"])
                    db.add(it)
                it.shop_id, it.meal, it.name = s["id"], meal, d["name"]
                it.price = int(d["price"])
                it.veg, it.fried = bool(d["veg"]), bool(d.get("fried"))
                it.heavy = bool(d.get("heavy"))
                it.protein = bool(d.get("protein"))
                it.sort_order, it.active, it.updated_at = i, True, stamp
    db.flush()
    deactivated_shops = deactivated_items = 0
    for row in shop_rows.values():
        if row.active and row.id not in seed_shop_ids:
            row.active, row.updated_at = False, stamp
            deactivated_shops += 1
    for it in item_rows.values():
        if it.active and it.dish_id not in seed_dish_ids:
            it.active, it.updated_at = False, stamp
            deactivated_items += 1
    mess_count = 0
    seed_cells = set()
    for weekday, meals in seed_data.MESS_TIMETABLE.items():
        for meal, dishes in meals.items():
            if not dishes:
                continue
            seed_cells.add((weekday, meal))
            mess_count += 1
            d = dishes[0]
            row = mess_rows.get((weekday, meal))
            if row is None:
                row = MessMenuDefault(weekday=weekday, meal=meal)
                db.add(row)
            row.name = d["name"]
            row.veg, row.fried = bool(d["veg"]), bool(d.get("fried"))
            row.heavy = bool(d.get("heavy"))
            row.active, row.updated_at = True, stamp
    db.flush()
    for (weekday, meal), row in mess_rows.items():
        if row.active and (weekday, meal) not in seed_cells:
            row.active, row.updated_at = False, stamp
    result = {"changed": True, "version": version,
              "shops": len(seed_shop_ids), "items": item_count,
              "mess_cells": mess_count, "synced_at": stamp,
              "deactivated_shops": deactivated_shops,
              "deactivated_items": deactivated_items}
    if meta is None:
        meta = CatalogSyncMeta(id=1)
        db.add(meta)
    meta.version = version
    meta.shop_count, meta.item_count = len(seed_shop_ids), item_count
    meta.mess_count, meta.synced_at = mess_count, stamp
    meta.last_result_json = json.dumps(result)
    db.commit()
    # DB changed under the cache: drop it so the next read reloads
    # repaired rows (3 queries) instead of serving pre-sync data.
    clear_catalog_cache()
    return result


def catalog_status(db) -> dict:
    """Diagnostic for /api/health?catalog=1: counts, version hash and
    whether DB rows currently match the verified seed exactly.
    Always reads fresh (4 queries) and refreshes the cache — a
    diagnostic must never report TTL-stale state as prod truth."""
    meta = db.query(CatalogSyncMeta).filter_by(id=1).first()
    bundle = _catalog_bundle(db, fresh=True)
    shops, mess = bundle["shops"], bundle["mess"]
    return {
        "shops": len(shops),
        "items": sum(len(d) for s in shops for d in s["menu"].values()),
        "mess_cells": sum(len(m) for m in mess.values()),
        "inactive_shops": len(bundle["shops_all"]) - len(shops),
        "version": bundle["version"],
        "seed_version": seed_catalog_hash(),
        "matches_seed": bundle["version"] == seed_catalog_hash(),
        "last_sync": (json.loads(meta.last_result_json)
                      if meta and meta.last_result_json else None),
        "shop_ids": [s["id"] for s in shops],
    }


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
        # Real accounts start empty: friends are real people the user
        # adds by registered username. The shared demo account is the
        # one exception — it is a judge account with seeded history
        # (ensure_judge_demo below), never a blank first look.
        user = User(id=user_id)
        db.add(user)
        db.commit()
    if user_id == "demo":
        ensure_judge_demo(db, user)
    return user


# ---------------------------------------------------------------- mess menu
MEALS = ("breakfast", "lunch", "dinner")
MESS_DISH_MAX_LEN = 120


def seed_mess_menu(db=None) -> dict:
    """The default mess timetable as the API shape:
    {"0".."6": {meal: dish name}}, "" where the mess serves nothing.
    Reads DB mess_menu_defaults when a session is given (the live
    path); seed constants only as a no-session fallback."""
    timetable = mess_timetable_from_db(db) if db is not None \
        else seed_data.MESS_TIMETABLE
    if db is not None and not timetable:
        sync_catalog(db)
        timetable = mess_timetable_from_db(db)
    out = {}
    for weekday in range(7):
        day = timetable.get(weekday, {})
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


def merged_mess_menu(user: User, db=None) -> dict:
    """Seed menu with the user's saved dishes overlaid. A saved empty
    string means 'not set', so the seed dish shows through — the same
    fallback the engine uses."""
    merged = seed_mess_menu(db)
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


def week_numbers(db, user: User, now: datetime, events=None):
    """Confirmed / unconfirmed spend this week, from meal events.
    `events` lets a caller that already loaded the user's meal
    events (build_snapshot) share them instead of re-querying."""
    start, days_left = _week_bounds(user, now)
    if events is None:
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
    from .engine import meal_cap_numbers, resolve_meal_slot
    meal, _, meal_dt = resolve_meal_slot(now)
    # Week maths as of the meal's date: Saturday night deciding
    # Sunday breakfast sees Sunday's days_left; Sunday night
    # deciding Monday breakfast sees the fresh week.
    wn = week_numbers(db, friend, meal_dt)
    money_left = (friend.weekly_allowance - wn["confirmed_spent"]
                  - wn["unconfirmed"])
    try:
        habits = _habits_with_learned(learned_patterns(db, friend, now))
    except Exception:  # noqa: BLE001 - seed habits are a fine fallback
        habits = seed_data.WEEKDAY_HABITS
    return meal_cap_numbers(money_left, wn["days_left"], meal_dt, meal,
                            habits, weekly_pool=True)["meal_cap"]


def squad_member_dict(db, member: SquadMember, now: datetime,
                      friend: User | None = None,
                      friend_loaded: bool = False) -> dict:
    """API/snapshot shape for one member. Linked members read cap and
    veg flags live from the friend; if the friend account is gone,
    fall back to the stored values and report linked=False.
    squad_dicts preloads friends in bulk and passes them in."""
    if not friend_loaded:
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
    members = (db.query(SquadMember).filter_by(user_id=user_id)
               .order_by(SquadMember.id).all())
    friend_ids = [m.friend_user_id for m in members if m.friend_user_id]
    friends = {}
    if friend_ids:
        friends = {u.id: u for u in db.query(User)
                   .filter(User.id.in_(friend_ids)).all()}
    return [squad_member_dict(db, m, now,
                              friend=friends.get(m.friend_user_id),
                              friend_loaded=True)
            for m in members]


def recent_history(db, user: User, now: datetime, days: int = 7,
                   events=None):
    cutoff = (now - timedelta(days=days)).date()
    if events is None:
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
        from .engine import resolve_meal_slot
        meal, _, meal_dt = resolve_meal_slot(now)
        week_start = date.fromisoformat(scenario["week_start"])
        days_left = min(7, max(1, 7 - (meal_dt.date() - week_start).days))
        mess_dishes = seed_data.MESS_TIMETABLE.get(meal_dt.weekday(), {}).get(
            meal, [])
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

    # One meal-events load serves week numbers and recent history.
    meal_events = db.query(MealEvent).filter_by(user_id=user.id).all()
    from .engine import resolve_meal_slot
    meal, _, meal_dt = resolve_meal_slot(now)
    # Everything date-scoped keys off the meal's date, not the
    # request clock: after 22:00 the decision is tomorrow's
    # breakfast, so week bounds/days_left, mess menu, learned
    # mining and squad caps all roll forward with it. Saturday
    # 22:51 -> Sunday breakfast, days_left 1, money_left unchanged
    # (same Mon-Sun cycle, Saturday spend still counted). Sunday
    # 22:30 -> Monday breakfast in the next anchor cycle:
    # days_left 7 and prior-cycle spend excluded (fresh week).
    # Monday 00:30 is already the new day: same-day breakfast in
    # the new cycle. The anchor is a Monday (column default /
    # judge seed), so cycles align Mon-Sun.
    wn = week_numbers(db, user, meal_dt, events=meal_events)
    # Live decisions read the DB catalog/mess defaults (synced from
    # verified seed data at cold start). No per-request resync: a DB
    # price change must flow into candidates/AI immediately.
    catalog = catalog_from_db(db)
    timetable = mess_timetable_from_db(db)
    if not catalog or not timetable:
        sync_catalog(db)
        catalog = catalog_from_db(db)
        timetable = mess_timetable_from_db(db)
    mess_dishes = timetable.get(meal_dt.weekday(), {}).get(meal, [])
    custom_dish = custom_mess_dish(user, meal_dt.weekday(), meal)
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
        learned = learned_patterns(db, user, meal_dt)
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
        "history": recent_history(db, user, meal_dt, events=meal_events),
        "mess": {"available": bool(mess_dishes), "dishes": mess_dishes},
        # Linked friends contribute their live cap + current flags;
        # empty squad -> engine caps at the user's own meal cap.
        "squad": squad_dicts(db, user.id, meal_dt),
        "blind": ({"active": True, "anon_min_cap": blind.anon_min_cap,
                   "anon_veg": bool(blind.anon_veg),
                   "anon_no_deep_fried": bool(blind.anon_no_deep_fried)}
                  if blind else None),
        "catalog": catalog,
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
def shop_by_id(shop_id: str | None, db=None) -> dict | None:
    """Shop dict by id. With a session, reads DB rows (inactive shops
    included, so history enrichment still resolves closed outlets);
    without one, seed constants (scenario/benchmark helpers only)."""
    if db is not None:
        # Cached bundle lookup: zero queries warm, and no deepcopy
        # of the whole catalog for one shop.
        for shop in _catalog_bundle(db)["shops_all"]:
            if shop["id"] == shop_id:
                return copy.deepcopy(shop)
        return None
    for shop in seed_data.EATERIES:
        if shop["id"] == shop_id:
            return shop
    return None


def shop_travel_mins(shop_id: str | None, db=None) -> int | None:
    """Walk time for a shop; the mess is a 2-minute walk by definition."""
    if shop_id == "mess":
        return 2
    shop = shop_by_id(shop_id, db)
    return shop["walk_mins"] if shop else None


def dish_tags(shop_id: str | None, dish_name: str | None,
              db=None) -> tuple[bool, bool]:
    """(heavy, veg) for a dish by shop + name, searching every meal.
    Unknown dish -> (False, False): tags are never guessed."""
    shop = shop_by_id(shop_id, db)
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
            travel_mins = shop_travel_mins(shop_id, db)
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
    # Shop names from the cached catalog bundle, resolved once.
    # This used to call shop_by_id per event, and shop_by_id
    # reloaded the entire catalog (2 queries) per call: 74 demo
    # events = 148 round trips inside every snapshot.
    names = {shop["id"]: shop["name"]
             for shop in _catalog_bundle(db)["shops_all"]}
    out = []
    for e in rows:
        out.append({
            "ts": e.ts, "weekday": e.weekday, "meal": e.meal,
            "kind": e.kind, "intent": e.intent, "shop_id": e.shop_id,
            "shop_name": names.get(e.shop_id, e.shop_id),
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


# ---------------------------------------------------------------- judge demo
# The shared demo account is a judging account: five past weeks of
# patterned history plus a lived-in current week, seeded relative to
# today so it never goes stale. Judges tap demo and immediately see
# learned patterns, a memory report, history-shaped picks and a
# realistic budget — not a blank fresh user. Real registered users
# are never seeded or touched by any of this.
#
# Judgement calls:
# - Conversion is marker-based, not "no events": the production demo
#   user already had test events, so the first access after this
#   change wipes demo-owned rows once and seeds the judge history.
#   A judge_seed marker event makes every later access a no-op, so
#   judge interactions (commits, skips, chat) persist until reset.
# - The memory report is composed deterministically from the mined
#   pattern notes at seed time (labelled as seeded history). No LLM
#   call on the demo path: seeding stays fast, offline and
#   reproducible. The normal lazy LLM refresh replaces it after
#   enough new real events, exactly as for any user.
# - Squad members are dated demo presets with caps high enough not
#   to bind ordinary picks; they exist so the group-cap UI is
#   visible, and are named as demo friends so nobody mistakes them
#   for registered users.
# - No SkipRecord rows are seeded: Tuesday mess avoidance lives in
#   learning events, so no shop starts muted or hidden for judges.
JUDGE_SEED_KIND = "judge_seed"
JUDGE_SEED_VERSION = "v1"
_MEAL_TIMES = {"breakfast": (8, 15), "lunch": (13, 0), "dinner": (20, 0)}


def _clear_user_rows(db, user_id: str, include_learning: bool = False):
    models = [MealEvent, SkipRecord, SquadMember, BlindSession,
              DecisionLog, RankingCache]
    if include_learning:
        models += [LearningEvent, UserMemory]
    for model in models:
        db.query(model).filter_by(user_id=user_id).delete()


def _catalog_dish(shop_id: str, dish_id: str, catalog: list[dict]):
    shop = next((s for s in catalog if s["id"] == shop_id), None)
    for dishes in (shop or {}).get("menu", {}).values():
        for dish in dishes:
            if dish["dish_id"] == dish_id:
                return shop, dish
    raise KeyError(f"judge seed dish missing from catalog: {dish_id}")


def _judge_seed_events(monday: date, now: datetime,
                       catalog: list[dict], timetable: dict):
    """(dt, kind, intent, shop_id, dish_id, dish_name, cost, travel,
    heavy, veg, meal_status) rows, oldest first.

    Five full past weeks run the weekly template; the current week
    runs the same template up to the current moment, so spend,
    rollover and recent history always look lived-in on any weekday.
    Prices/tags are read from the live catalog and mess timetable at
    seed time — if the catalog changes, the history follows it.
    """
    rows = []

    def at(day: date, meal: str, minute_shift: int = 0) -> datetime:
        hour, minute = _MEAL_TIMES[meal]
        return (datetime(day.year, day.month, day.day, hour, minute)
                + timedelta(minutes=minute_shift))

    def mess_commit(day, meal, status="confirmed"):
        dish = timetable[day.weekday()][meal][0]
        rows.append((at(day, meal), "commit", None, "mess", "",
                     dish["name"], 0, 2, bool(dish.get("heavy")),
                     bool(dish.get("veg")), status))

    def outside_commit(day, meal, shop_id, dish_id, status="confirmed"):
        shop, dish = _catalog_dish(shop_id, dish_id, catalog)
        rows.append((at(day, meal), "commit", None, shop_id, dish_id,
                     dish["name"], int(dish["price"]), shop["walk_mins"],
                     bool(dish.get("heavy")), bool(dish.get("veg")),
                     status))

    def learn(day, meal, kind, intent, shop_id=None, dish_name=None,
              cost=None, travel=None, heavy=False, veg=False,
              minute_shift=0):
        rows.append((at(day, meal, minute_shift), kind, intent, shop_id,
                     None, dish_name, cost, travel, heavy, veg, None))

    def week_template(week_monday: date, index: int, upto: datetime | None):
        """One week of the judge's habits. `index` 0=oldest past week,
        5=current week (upto=now filters it to meals already past)."""
        start = len(rows)
        mon = week_monday
        tue, wed, thu, fri, sat, sun = (mon + timedelta(days=n)
                                        for n in range(1, 7))
        # Monday breakfast at mess — a baseline, kept sparse so it
        # does not drown the interesting patterns in the report.
        mess_commit(mon, "breakfast")
        # Monday dinner: mess chicken biriyani, liked and checked in.
        mess_commit(mon, "dinner")
        if index < 5:  # current week's check-ins are the judge's to do
            learn(mon, "dinner", "checkin", "confirmed", "mess",
                  timetable[0]["dinner"][0]["name"], 0, 2,
                  heavy=True, minute_shift=45)
        # Tuesday dinner: mess appam/idiyappam skipped, canteen instead.
        learn(tue, "dinner", "skip", None, "mess",
              timetable[1]["dinner"][0]["name"], 0, 2,
              veg=True, minute_shift=-15)
        outside_commit(tue, "dinner", "cusat_restaurant",
                       "cus_chapathi_egg_curry_d")
        # Wednesday lunch: asks for quicker, commits to the canteen.
        shop, dish = _catalog_dish("cusat_restaurant",
                                   "cus_chapathi_egg_curry", catalog)
        learn(wed, "lunch", "chat", "faster", "cusat_restaurant",
              dish["name"], int(dish["price"]), shop["walk_mins"],
              veg=bool(dish.get("veg")), minute_shift=-5)
        outside_commit(wed, "lunch", "cusat_restaurant",
                       "cus_chapathi_egg_curry")
        # Thursday dinner: out for biriyani most weeks, mess majboos
        # the others; an occasional "why this one?" at lunch.
        if index in (1, 3, 4, 5):
            outside_commit(thu, "dinner", "cusat_restaurant",
                           "cus_chicken_biriyani_d")
        else:
            mess_commit(thu, "dinner")
        if index in (0, 2):
            learn(thu, "lunch", "chat", "explain", "cusat_restaurant",
                  "Meals", 45, 3, veg=True, minute_shift=-10)
        # Friday dinner: Al Taza chicken shawarma, the weekly treat.
        outside_commit(fri, "dinner", "al_taza", "taza_chicken_shawarma_d")
        if index < 5:
            learn(fri, "dinner", "checkin", "confirmed", "al_taza",
                  "Chicken Shawarma", 155, 12, minute_shift=50)
        # Saturday lunch: mess sadhya most weeks, CAFE CUSAT otherwise.
        if index in (0, 2, 4, 5):
            mess_commit(sat, "lunch")
        else:
            outside_commit(sat, "lunch", "cafe_cusat", "cafe_meals")
        # Sunday lunch: mess ghee rice usually, CAFE biriyani sometimes;
        # an occasional budget question at dinner.
        if index in (1, 3):
            outside_commit(sun, "lunch", "cafe_cusat",
                           "cafe_chicken_biriyani")
        else:
            mess_commit(sun, "lunch")
        if index in (1, 3):
            learn(sun, "dinner", "chat", "budget", "mess",
                  timetable[6]["dinner"][0]["name"], 0, 2,
                  veg=True, minute_shift=-20)
        if upto is not None:
            rows[start:] = [r for r in rows[start:] if r[0] <= upto]

    for weeks_ago in (5, 4, 3, 2, 1):
        week_template(monday - timedelta(days=7 * weeks_ago),
                      5 - weeks_ago, None)
    week_template(monday, 5, upto=now)
    # Guarantee visible current-week spend even on a Monday morning:
    # one canteen lunch commit today (the week has begun, money has
    # moved). On every other weekday the template already spent.
    current_spend = sum(r[6] or 0 for r in rows
                        if r[10] in ("confirmed", "committed")
                        and r[0].date() >= monday)
    if current_spend == 0:
        outside_commit(monday, "lunch", "cafe_cusat", "cafe_meals")
    # The most recent current-week outside commit stays unconfirmed,
    # so the lazy check-in / pending state is visible in Analysis.
    for i in range(len(rows) - 1, -1, -1):
        r = rows[i]
        if (r[10] == "confirmed" and r[3] != "mess"
                and r[0].date() >= monday):
            rows[i] = r[:10] + ("committed",)
            break
    rows.sort(key=lambda r: r[0])
    return rows


def _judge_memory_report(patterns: list[dict]) -> str:
    """Deterministic report from mined pattern notes only — every
    claim is a counted fact from the seeded events, labelled as such."""
    # Most judge-legible patterns first, one per kind where possible:
    # the Friday treat, Wednesday speed, Tuesday mess avoidance and
    # shop loyalties tell the story better than raw strength order.
    priority = ("dinner_out_habit", "prefers_fast", "avoids_mess",
                "shop_affinity", "prefers_mess", "prefers_cheap",
                "heavy_preference")
    picked, seen_kinds = [], set()
    for kind in priority:
        for p in patterns:
            if p["kind"] == kind and kind not in seen_kinds:
                # Prefer the specific scope that carries the story.
                if kind == "prefers_fast" and p["scope_label"] != "Wednesday lunch":
                    continue
                if kind == "dinner_out_habit" and p["weekday"] != 4:
                    continue
                if kind == "shop_affinity" and p.get("shop_id") != "al_taza":
                    continue
                picked.append(p)
                seen_kinds.add(kind)
                break
    notes = [p["note"].removeprefix("Learned: ").rstrip(".")
             for p in picked[:6]]
    body = "; ".join(notes)
    return ("Judge demo account — seeded history, not a real student. "
            "Over the past five weeks this account's recorded habits: "
            + body + ".")


def seed_judge_demo(db, user: User, now: datetime | None = None) -> int:
    """(Re)seed the demo judge account from scratch. Caller clears
    demo rows first (ensure/reset do). Returns learning-event count."""
    now = now or now_ist()
    monday = now.date() - timedelta(days=now.weekday())
    user.name = "Judge Demo"
    user.weekly_allowance = 1000
    user.veg = False
    user.no_deep_fried = False
    user.high_protein = True
    user.heavy_frequency = "sometimes"
    user.week_start = monday.isoformat()
    user.next_class_at = None
    user.mess_menu = None
    catalog = catalog_from_db(db)
    timetable = mess_timetable_from_db(db)
    if not catalog or not timetable:
        sync_catalog(db)
        catalog = catalog_from_db(db)
        timetable = mess_timetable_from_db(db)
    for dt, kind, intent, shop_id, dish_id, dish_name, cost, travel, \
            heavy, veg, status in _judge_seed_events(monday, now,
                                                     catalog, timetable):
        db.add(LearningEvent(
            user_id=user.id, ts=dt.isoformat(), weekday=dt.weekday(),
            meal=_meal_for(dt), kind=kind, intent=intent,
            shop_id=shop_id, dish_name=dish_name, cost=cost,
            travel_mins=travel, heavy=bool(heavy), veg=bool(veg)))
        if status is not None:
            db.add(MealEvent(
                user_id=user.id, ts=dt.isoformat(), meal=_meal_for(dt),
                shop_id=shop_id, dish_id=dish_id or "",
                dish_name=dish_name, cost=int(cost or 0),
                heavy=bool(heavy), status=status))
    # Marker last: its presence means "judge history seeded, do not
    # wipe on access". The miner ignores unknown kinds.
    db.add(LearningEvent(
        user_id=user.id, ts=now.isoformat(), weekday=now.weekday(),
        meal=_meal_for(now), kind=JUDGE_SEED_KIND,
        intent=JUDGE_SEED_VERSION))
    # Demo squad presets (dated caps, named as demo friends).
    db.add(SquadMember(user_id=user.id, name="Demo friend — Asha",
                       cap=180, source="dated", set_days_ago=2,
                       veg=False, no_deep_fried=False))
    db.add(SquadMember(user_id=user.id, name="Demo friend — Rohan",
                       cap=160, source="dated", set_days_ago=2,
                       veg=False, no_deep_fried=False))
    db.flush()
    patterns = learned_patterns(db, user, now)
    count = (db.query(LearningEvent)
             .filter_by(user_id=user.id).count())
    db.add(UserMemory(
        user_id=user.id,
        report_text=_judge_memory_report(patterns),
        patterns_json=json.dumps(patterns),
        event_count=count,
        updated_at=now.isoformat()))
    db.commit()
    return count


def ensure_judge_demo(db, user: User) -> bool:
    """Seed the judge history on first demo access (converting any
    pre-existing demo test state once); no-op afterwards."""
    if user.id != "demo":
        return False
    marker = (db.query(LearningEvent)
              .filter_by(user_id=user.id, kind=JUDGE_SEED_KIND).first())
    if marker is not None:
        return False
    _clear_user_rows(db, user.id, include_learning=True)
    db.flush()
    seed_judge_demo(db, user)
    return True


def reset_user(db, user: User, restore_judge: bool = True):
    _clear_user_rows(db, user.id)
    db.query(Ping).delete()  # pings are global, per shop — no user_id
    if user.id == "demo":
        # Demo reset restores the judge state, not a blank user:
        # learning and memory are part of that state.
        _clear_user_rows(db, user.id, include_learning=True)
        db.flush()
        if restore_judge:
            seed_judge_demo(db, user)
        else:
            # Scenario seeding takes over the demo account; leave a
            # marker so auto-seeding does not wipe the scenario on
            # the next request. POST /api/reset restores the judge.
            now = now_ist()
            user.weekly_allowance = 1000
            user.week_start = date.today().isoformat()
            db.add(LearningEvent(
                user_id=user.id, ts=now.isoformat(),
                weekday=now.weekday(), meal=_meal_for(now),
                kind=JUDGE_SEED_KIND, intent="scenario"))
            db.commit()
        return
    user.weekly_allowance = 1000
    user.week_start = date.today().isoformat()
    db.commit()
    # Real users: squad stays empty after reset — friends are real
    # people added by username, and learning history is kept.
