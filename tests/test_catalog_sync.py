"""Real-data sync: verified seed catalog/menu live in DB tables,
sync repairs stale rows, deactivates closed shops, preserves user
history/custom menus, and live decisions/AI candidates price from
DB rows."""
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

DB = "/tmp/test_messmind_catalog_sync.db"
if os.path.exists(DB):
    os.remove(DB)
os.environ["DATABASE_URL"] = "sqlite:///" + DB

from app import seed_data, store  # noqa: E402
store._engine = None
store._Session = None

from fastapi.testclient import TestClient  # noqa: E402
from app.engine import decide  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)


def _db():
    return store.session()


def test_cold_start_syncs_real_catalog_and_mess_to_db():
    db = _db()
    try:
        status = store.catalog_status(db)
        assert status["matches_seed"] is True
        assert status["shops"] == 9
        assert status["shop_ids"] == [s["id"] for s in seed_data.EATERIES]
        assert status["items"] == sum(
            len(d) for s in seed_data.EATERIES for d in s["menu"].values())
        assert status["mess_cells"] == 21
        assert status["last_sync"]["changed"] is True
        # DB catalog reconstructs the seed exactly, prices included.
        assert store.catalog_from_db(db) == seed_data.EATERIES
        assert store.mess_timetable_from_db(db) == seed_data.MESS_TIMETABLE
    finally:
        db.close()


def test_stale_rows_repaired_closed_shop_deactivated_history_kept():
    db = _db()
    try:
        user = store.get_or_create_user(db, "sync-history-user")
        db.add(store.MealEvent(
            user_id=user.id, ts="2026-12-11T20:00:00", meal="dinner",
            shop_id="sree_aryaas", dish_id="old_dosa", dish_name="Dosa",
            cost=60, heavy=False, status="confirmed"))
        # Stale price + a closed shop from an old seed + stale mess.
        item = db.query(store.CatalogItem).filter_by(
            dish_id="cus_meals").first()
        item.price = 999
        db.add(store.CatalogShop(
            id="sree_aryaas", name="Hotel Sree Aryaas", area="Old",
            walk_mins=5, auto_mins=4, auto_cost=20, speed="fast",
            prep_mins=6, open_json='{"lunch": [660, 930]}',
            sort_order=99, active=True, updated_at="2026-01-01"))
        db.add(store.CatalogItem(
            dish_id="old_dosa", shop_id="sree_aryaas", meal="lunch",
            name="Dosa", price=60, veg=True, sort_order=0, active=True,
            updated_at="2026-01-01"))
        mess = db.query(store.MessMenuDefault).filter_by(
            weekday=0, meal="dinner").first()
        mess.name = "Stale placeholder"
        db.commit()

        result = store.sync_catalog(db)
        assert result["changed"] is True
        assert result["deactivated_shops"] == 1
        assert result["deactivated_items"] == 1
        assert store.catalog_status(db)["matches_seed"] is True
        assert db.query(store.CatalogItem).filter_by(
            dish_id="cus_meals").first().price == 45
        # Closed shop excluded from decisions but name still resolves
        # for history enrichment (deactivate, not delete).
        assert "sree_aryaas" not in [
            s["id"] for s in store.catalog_from_db(db)]
        assert store.shop_by_id("sree_aryaas", db)["name"] == \
            "Hotel Sree Aryaas"
        history = db.query(store.MealEvent).filter_by(
            user_id=user.id).all()
        assert len(history) == 1 and history[0].cost == 60
    finally:
        db.close()


def test_sync_idempotent_no_duplicates():
    db = _db()
    try:
        first = store.sync_catalog(db)
        second = store.sync_catalog(db)
        assert first["changed"] is False  # already synced above
        assert second == first
        assert db.query(store.CatalogShop).filter_by(active=True).count() == 9
        assert db.query(store.CatalogItem).filter_by(active=True).count() == \
            first["items"]
        assert db.query(store.MessMenuDefault).filter_by(
            active=True).count() == 21
    finally:
        db.close()


def test_db_price_change_flows_into_snapshot_and_candidates():
    db = _db()
    try:
        user = store.get_or_create_user(db, "sync-price-user")
        item = db.query(store.CatalogItem).filter_by(
            dish_id="cus_meals").first()
        item.price = 41
        db.commit()
        # Catalog reads are cached in-process for a short TTL
        # (60s default, see store.CATALOG_CACHE_TTL_SECS): a direct
        # DB edit appears within the TTL, or immediately after a
        # cache clear / sync. Clear it to prove the snapshot prices
        # from the DB row, not seed constants.
        store.clear_catalog_cache()
        snap = store.build_snapshot(db, user, datetime(2026, 12, 16, 13, 0))
        shop = next(s for s in snap["catalog"]
                    if s["id"] == "cusat_restaurant")
        meals = next(d for d in shop["menu"]["lunch"]
                     if d["dish_id"] == "cus_meals")
        assert meals["price"] == 41
        decision = decide(snap)
        pool = decision.get("_candidate_pool", [])
        cand = next(c for c in pool if c["dish_id"] == "cus_meals")
        # Walkable shop: landed cost is the DB dish price itself.
        assert cand["landed_cost"] == 41
        # Restore verified price for later tests.
        store.sync_catalog(db)
        assert db.query(store.CatalogItem).filter_by(
            dish_id="cus_meals").first().price == 45
    finally:
        db.close()


def test_custom_mess_menu_preserved_default_is_sagar():
    db = _db()
    try:
        user = store.get_or_create_user(db, "sync-menu-user")
        store.save_mess_menu(db, user,
                             {"0": {"dinner": "My hostel special"}})
        store.sync_catalog(db)
        merged = store.merged_mess_menu(user, db)
        assert merged["0"]["dinner"] == "My hostel special"
        # Untouched cells show the real Sagar default from DB.
        assert merged["0"]["lunch"] == \
            seed_data.MESS_TIMETABLE[0]["lunch"][0]["name"]
        assert merged["6"]["dinner"] == "Kanji + payar + chammanthi"
        fresh = store.get_or_create_user(db, "sync-menu-fresh")
        assert store.merged_mess_menu(fresh, db)["4"]["dinner"] == \
            "Porotta + chilli gobi + black tea"
    finally:
        db.close()


def test_health_catalog_diagnostic_shape():
    r = client.get("/api/health?catalog=1")
    assert r.status_code == 200, r.text
    cat = r.json()["catalog"]
    assert cat["shops"] == 9
    assert cat["items"] > 50
    assert cat["mess_cells"] == 21
    assert cat["matches_seed"] is True
    assert cat["version"] == cat["seed_version"]
    assert len(cat["version"]) == 64
    assert cat["last_sync"]["shops"] == 9
    assert "cusat_restaurant" in cat["shop_ids"]
    # Plain health stays lean.
    assert "catalog" not in client.get("/api/health").json()
