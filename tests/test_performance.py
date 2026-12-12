"""Query-count regression tests.

Prod incident 12 Dec 2026: /api/today took 41.6s. Cause: learning
enrichment reloaded the whole catalog (2 queries) per event —
74 judge-demo events = 148 queries, each a Vercel(iad1)->Neon
(ap-southeast-1) round trip. These tests pin the fix: bulk catalog
load (3 queries), 60s in-process cache (0 catalog queries warm),
and no per-event/per-shop round trips anywhere.
"""
import os
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

DB = "/tmp/test_messmind_performance.db"
if os.path.exists(DB):
    os.remove(DB)
os.environ["DATABASE_URL"] = "sqlite:///" + DB

from sqlalchemy import event  # noqa: E402

from app import store  # noqa: E402

store._engine = None
store._Session = None
store.clear_catalog_cache()

CATALOG_TABLES = ("catalog_shops", "catalog_items",
                  "mess_menu_defaults", "catalog_sync_meta")


class QueryCounter:
    def __init__(self):
        self.total = 0
        self.catalog = 0

    def __call__(self, conn, cursor, statement, parameters,
                 context, executemany):
        self.total += 1
        low = statement.lower()
        if any(t in low for t in CATALOG_TABLES):
            self.catalog += 1


def _counted(fn):
    """Run fn(db) counting SQL statements on the store engine."""
    db = store.session()  # init/sync outside the counted window
    counter = QueryCounter()
    event.listen(store._engine, "before_cursor_execute", counter)
    try:
        start = time.perf_counter()
        out = fn(db)
        elapsed = time.perf_counter() - start
    finally:
        event.remove(store._engine, "before_cursor_execute", counter)
        db.close()
    return out, counter, elapsed


def _demo(db):
    return store.get_or_create_user(db, "demo")


def test_snapshot_query_counts_cold_and_warm():
    now = datetime(2026, 12, 12, 20, 0)
    # Warm the judge seed first (outside counted windows).
    db = store.session()
    _demo(db)
    db.close()

    store.clear_catalog_cache()
    snap, cold, _ = _counted(
        lambda db: store.build_snapshot(db, _demo(db), now))
    assert snap["catalog"], "snapshot must carry the DB catalog"
    # Cold cache: one bulk load = 3 catalog queries, total stays low.
    assert cold.catalog <= 6, cold.catalog
    assert cold.total <= 16, cold.total

    snap2, warm, elapsed = _counted(
        lambda db: store.build_snapshot(db, _demo(db), now))
    assert snap2["catalog"] == snap["catalog"]
    # Warm cache: zero catalog queries, single-digit total.
    assert warm.catalog == 0, warm.catalog
    assert warm.total <= 10, warm.total
    assert elapsed < 0.2, f"snapshot build {elapsed:.3f}s local"


def test_learning_enrichment_no_per_event_queries():
    db = store.session()
    _demo(db)
    db.close()
    events, counter, _ = _counted(
        lambda db: store.learning_event_dicts(db, "demo"))
    assert len(events) >= 50  # judge history is the stress case
    assert counter.catalog == 0
    assert counter.total <= 2  # the events query itself (+/-1)
    assert all(e["shop_name"] for e in events if e["shop_id"])


def test_shop_lookups_cached():
    db = store.session()
    _demo(db)
    db.close()
    store.clear_catalog_cache()
    _, cold, _ = _counted(lambda db: store.shop_by_id("al_taza", db))
    assert cold.catalog <= 3
    shop, warm, _ = _counted(
        lambda db: (store.shop_by_id("al_taza", db),
                    store.dish_tags("al_taza", "Chicken Shawarma", db),
                    store.shop_travel_mins("al_taza", db)))
    assert shop[0]["name"] == "Al Taza"
    assert warm.total == 0


def test_sync_hash_check_is_bulk_and_writeless():
    _, counter, _ = _counted(lambda db: store.sync_catalog(db))
    # meta + shops + items + mess; no per-row lookups, no writes
    # counted separately here but total must stay tiny.
    assert counter.total <= 5, counter.total


def test_catalog_status_fresh_and_bulk():
    status, counter, _ = _counted(lambda db: store.catalog_status(db))
    assert status["matches_seed"] is True
    assert counter.total <= 5, counter.total


def test_cache_ttl_and_clear(monkeypatch):
    db = store.session()
    try:
        _demo(db)
        item = db.query(store.CatalogItem).filter_by(
            dish_id="cus_meals").first()
        original = item.price
        item.price = original + 7
        db.commit()

        def price():
            shop = next(s for s in store.catalog_from_db(db)
                        if s["id"] == "cusat_restaurant")
            return next(d["price"] for d in shop["menu"]["lunch"]
                        if d["dish_id"] == "cus_meals")

        # Within TTL the cached price stands (documented tradeoff).
        assert price() == original
        # Cache clear: DB price appears immediately.
        store.clear_catalog_cache()
        assert price() == original + 7
        # TTL=0 disables caching entirely.
        monkeypatch.setattr(store, "CATALOG_CACHE_TTL_SECS", 0)
        item.price = original + 9
        db.commit()
        assert price() == original + 9
        # Sync repairs back to the verified seed price.
        store.sync_catalog(db)
        assert price() == original
    finally:
        # Never leave a mutated price behind for other test modules
        # sharing this process/DB.
        try:
            store.sync_catalog(db)
        except Exception:
            pass
        db.close()
