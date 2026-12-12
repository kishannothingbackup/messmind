"""session() init must be atomic/retryable.

Regression: session() used to assign the global _engine before
create_all/migrations ran. If either raised once in a warm serverless
instance, _Session stayed None forever and every later call failed
with "'NoneType' object is not callable", hiding the original error.
"""
import os
import tempfile

os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(
    tempfile.mkdtemp(), "session-init.db")

import pytest

from app import store


@pytest.fixture(autouse=True)
def _reset_globals():
    store._engine = None
    store._Session = None
    yield
    store._engine = None
    store._Session = None


def test_failed_init_propagates_and_next_call_retries(monkeypatch):
    real_create_all = store.Base.metadata.create_all
    calls = {"n": 0}

    def flaky_create_all(bind=None, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("transient create_all failure")
        return real_create_all(bind=bind, **kwargs)

    monkeypatch.setattr(store.Base.metadata, "create_all",
                        flaky_create_all)

    # Original error surfaces, globals left clean for a retry.
    with pytest.raises(RuntimeError, match="transient create_all"):
        store.session()
    assert store._engine is None
    assert store._Session is None

    # Next call retries init and succeeds — no stuck NoneType.
    db = store.session()
    try:
        assert store._Session is not None
        user = store.get_or_create_user(db, "demo")
        assert user.id == "demo"
    finally:
        db.close()


def test_failed_migration_also_retries(monkeypatch):
    real_ensure = store._ensure_auth_columns
    calls = {"n": 0}

    def flaky_ensure(engine):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("transient migration failure")
        return real_ensure(engine)

    monkeypatch.setattr(store, "_ensure_auth_columns", flaky_ensure)

    with pytest.raises(RuntimeError, match="transient migration"):
        store.session()
    assert store._engine is None
    assert store._Session is None

    db = store.session()
    db.close()
