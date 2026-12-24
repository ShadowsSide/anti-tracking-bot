import asyncio
from types import SimpleNamespace

import pytest
from telegram.error import InvalidToken
from telegram.ext import Updater

from anti_tracking_bot import bot as botmod
from anti_tracking_bot.bot import PollingWatch


class DeadTokenBot:
    """最小的假 bot：getUpdates 一律 401。"""

    async def initialize(self):
        pass

    async def delete_webhook(self, **kwargs):
        return True

    async def get_updates(self, **kwargs):
        await asyncio.sleep(0.01)
        raise InvalidToken("Unauthorized")


def _app(running=True, updater_running=True):
    stopped = []
    return SimpleNamespace(
        running=running,
        updater=SimpleNamespace(running=updater_running),
        stopped=stopped,
        stop_running=lambda: stopped.append(True),
    )


def _poll_with_dead_token(before_polling_dies):
    """用库里真的 Updater：轮询任务改名或行为变了，这里会失败，而不是悄悄失去保护。"""
    async def scenario():
        updater, watch = Updater(DeadTokenBot(), asyncio.Queue()), PollingWatch()
        app = _app()
        app.updater = updater
        await updater.initialize()
        await updater.start_polling(poll_interval=0)
        if before_polling_dies:
            assert watch.failure(app) is None and watch.task is not None
        await asyncio.sleep(0.2)
        return watch.failure(app)

    return asyncio.run(scenario())


def test_notices_when_the_real_updater_stops_polling():
    assert _poll_with_dead_token(before_polling_dies=True) == "Unauthorized"


def test_notices_when_polling_died_before_the_first_check():
    assert _poll_with_dead_token(before_polling_dies=False) == "polling task is gone"


@pytest.mark.parametrize("running, updater_running", [(False, False), (False, True), (True, False)])
def test_starting_up_or_shutting_down_is_not_a_failure(running, updater_running):
    async def scenario():
        return PollingWatch().failure(_app(running, updater_running))

    assert asyncio.run(scenario()) is None


def test_heartbeat_stops_and_app_stops_when_polling_is_dead(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTI_TRACKING_BOT_HEARTBEAT_FILE", str(tmp_path / "hb"))
    app = _app()
    asyncio.run(asyncio.wait_for(botmod._heartbeat_forever(app), 1))  # 正常情况下它不会结束
    assert app.stopped and not (tmp_path / "hb").exists()


def test_main_exits_without_printing_the_token(monkeypatch):
    def run_polling(**kwargs):
        raise InvalidToken("The token `123456:SECRET` was rejected by the server.")

    monkeypatch.setattr(botmod, "build_application", lambda *a: SimpleNamespace(run_polling=run_polling))
    monkeypatch.setattr(botmod, "load_dotenv", lambda: None)
    monkeypatch.setattr(botmod, "configure_logging", lambda *a: None)
    monkeypatch.setenv("BOT_TOKEN", "123456:SECRET")
    with pytest.raises(SystemExit) as e:
        botmod.main()
    assert e.value.code and "BOT_TOKEN" in e.value.code and "SECRET" not in e.value.code
