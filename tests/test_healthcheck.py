import os

from anti_tracking_bot import healthcheck
from anti_tracking_bot.bot import build_application


def test_missing_heartbeat_is_unhealthy(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTI_TRACKING_BOT_HEARTBEAT_FILE", str(tmp_path / "hb"))
    ok, message = healthcheck.check()
    assert not ok and "no heartbeat" in message


def test_fresh_and_stale_heartbeat(tmp_path, monkeypatch):
    path = tmp_path / "hb"
    monkeypatch.setenv("ANTI_TRACKING_BOT_HEARTBEAT_FILE", str(path))
    monkeypatch.setenv("ANTI_TRACKING_BOT_HEARTBEAT_MAX_AGE", "60")
    healthcheck.write_heartbeat()
    mtime = os.path.getmtime(path)
    assert healthcheck.check(now=mtime + 10)[0]
    ok, message = healthcheck.check(now=mtime + 61)
    assert not ok and "old" in message


def test_main_exit_code(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTI_TRACKING_BOT_HEARTBEAT_FILE", str(tmp_path / "hb"))
    assert healthcheck.main() == 1
    healthcheck.write_heartbeat()
    assert healthcheck.main() == 0


def test_custom_api_url():
    app = build_application("123456:FAKE", "http://telegram:8081/bot")
    assert app.bot.base_url == "http://telegram:8081/bot123456:FAKE"
    assert build_application("123456:FAKE").bot.base_url.startswith("https://api.telegram.org/bot")


def test_updates_are_processed_concurrently():
    assert build_application("123456:FAKE").concurrent_updates > 1
