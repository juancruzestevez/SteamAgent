import time

from src.cache.cache_manager import CacheManager, cached


def test_cache_ignores_self_across_instances(tmp_path):
    """Verifica que @cached persista entre distintas instancias de una misma clase."""
    cm = CacheManager(db_path=tmp_path / "test_cache.db")
    calls = {"count": 0}

    class FakeClient:
        def __init__(self, user_id: str):
            self.user_id = user_id

        @cached(ttl=60, key_prefix="test_", manager=cm, include_attrs=("user_id",))
        def fetch(self, item: str) -> dict:
            calls["count"] += 1
            return {"user": self.user_id, "item": item}

    c1 = FakeClient("user_A")
    c2 = FakeClient("user_A")
    c3 = FakeClient("user_B")

    assert c1.fetch("games") == {"user": "user_A", "item": "games"}
    # Distinta instancia, mismo user_id → debe ser HIT
    assert c2.fetch("games") == {"user": "user_A", "item": "games"}
    assert calls["count"] == 1

    # Distinto user_id (incluido en include_attrs) → debe ser MISS
    assert c3.fetch("games") == {"user": "user_B", "item": "games"}
    assert calls["count"] == 2


def test_cache_does_not_store_error_dicts_or_none(tmp_path):
    cm = CacheManager(db_path=tmp_path / "test_err.db")
    calls = {"count": 0}

    @cached(ttl=60, manager=cm)
    def flaky(flag: str):
        calls["count"] += 1
        if flag == "err":
            return {"error": "temporal"}
        if flag == "none":
            return None
        return {"ok": True}

    assert flaky("err") == {"error": "temporal"}
    assert flaky("err") == {"error": "temporal"}
    assert calls["count"] == 2

    assert flaky("none") is None
    assert flaky("none") is None
    assert calls["count"] == 4

    assert flaky("ok") == {"ok": True}
    assert flaky("ok") == {"ok": True}
    assert calls["count"] == 5


def test_cache_ttl_expiration_and_cleanup(tmp_path):
    cm = CacheManager(db_path=tmp_path / "test_ttl.db")
    cm.set("short", {"x": 1}, ttl=0)
    time.sleep(0.02)
    assert cm.get("short") is None
    cm.set("expired_2", {"y": 2}, ttl=0)
    time.sleep(0.02)
    assert cm.cleanup() >= 1
