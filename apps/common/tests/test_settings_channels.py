"""Smoke tests that the channel-layer configuration is what we intend
for each settings module. These prevent silent regressions if someone
reinstates `InMemoryChannelLayer` on a production path."""
import importlib


def test_base_settings_use_redis_channel_layer(monkeypatch):
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    # Force a fresh import so env is read.
    import config.settings.base as base
    importlib.reload(base)
    assert base.CHANNEL_LAYERS["default"]["BACKEND"] == (
        "channels_redis.core.RedisChannelLayer"
    )
    hosts = base.CHANNEL_LAYERS["default"]["CONFIG"]["hosts"]
    assert hosts == ["redis://localhost:6379/0"]


def test_test_settings_override_back_to_inmemory():
    import config.settings.test as test_settings
    importlib.reload(test_settings)
    assert test_settings.CHANNEL_LAYERS["default"]["BACKEND"] == (
        "channels.layers.InMemoryChannelLayer"
    )


def test_cache_uses_the_db_after_the_channel_layer(monkeypatch):
    import config.settings.base as base
    for redis_url, cache_url in [
        ("redis://localhost:6379/0", "redis://localhost:6379/1"),
        ("redis://cache.example:6379/2", "redis://cache.example:6379/3"),
        ("redis://localhost:6379", "redis://localhost:6379/1"),
        ("redis://localhost:6379/0?db=5", "redis://localhost:6379/0?db=5"),
    ]:
        monkeypatch.setenv("REDIS_URL", redis_url)
        importlib.reload(base)
        assert base.CACHES["default"]["LOCATION"] == cache_url
        assert base.CHANNEL_LAYERS["default"]["CONFIG"]["hosts"] == [redis_url]


def test_tls_redis_auth_token_reaches_channels_cache_and_clients(monkeypatch):
    """REDIS_AUTH_TOKEN goes into the URL's password for every consumer, and the cache
    still moves to the next db with a password in the URL."""
    import config.settings.base as base

    monkeypatch.setenv("REDIS_URL", "rediss://tls.example:6379/2")
    monkeypatch.setenv("REDIS_AUTH_TOKEN", "t0k/en")
    try:
        importlib.reload(base)
        assert base.ACE_REDIS_URL == "rediss://:t0k%2Fen@tls.example:6379/2"
        assert base.CHANNEL_LAYERS["default"]["CONFIG"]["hosts"] == [base.ACE_REDIS_URL]
        assert base.CACHES["default"]["LOCATION"] == "rediss://:t0k%2Fen@tls.example:6379/3"
    finally:
        monkeypatch.delenv("REDIS_AUTH_TOKEN")
        monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
        importlib.reload(base)
