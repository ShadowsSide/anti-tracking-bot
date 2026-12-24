"""消息处理函数：真实的 telegram 对象 + 假的网络，检查 bot 回复了什么。"""

import asyncio
import datetime
import logging
from types import SimpleNamespace

import httpx
import pytest
from telegram import Chat, InlineQuery, Message, MessageEntity, Update, User

from anti_tracking_bot import bot as botmod
from anti_tracking_bot.concurrency import FairUpdateProcessor
from anti_tracking_bot.resolver import Resolver

BV = "https://www.bilibili.com/video/BV1Nt4y1D7pW"
AV = "https://www.bilibili.com/video/av626524324"


async def _allow(host, port):
    return None


def _handler(request):
    if request.url.path == "/slow":
        raise httpx.ReadTimeout("slow")
    if request.url.path == "/ok":
        return httpx.Response(302, headers={"location": "https://example.com/?utm_source=x&id=1"})
    return httpx.Response(404)


def _context():
    resolver = Resolver(httpx.AsyncClient(transport=httpx.MockTransport(_handler)), host_validator=_allow)
    return SimpleNamespace(application=SimpleNamespace(bot_data={"resolver": resolver}))


def _message(text, chat_type=Chat.PRIVATE, reply_to=None):
    entities = []
    for word in text.split():
        if word.startswith("https://"):
            entities.append(MessageEntity(MessageEntity.URL, text.index(word), len(word)))
    return Message(1, datetime.datetime.now(datetime.UTC), Chat(1, chat_type), text=text, entities=entities,
                   from_user=User(1, "u", False), reply_to_message=reply_to)


@pytest.fixture()
def replies(monkeypatch):
    sent = []

    async def reply_text(self, text, **kwargs):
        sent.append(text)

    monkeypatch.setattr(Message, "reply_text", reply_text)
    return sent


def _run(handler, message):
    asyncio.run(handler(Update(1, message=message), _context()))


def test_private_message(replies):
    _run(botmod.on_private_message, _message("https://bit.ly/ok"))
    assert replies == ["https://example.com/?id=1"]


@pytest.mark.parametrize("path, reason", [("gone", "HTTP 404"), ("slow", "请求超时")])
def test_unexpanded_short_link_is_not_reported_as_clean(replies, path, reason):
    _run(botmod.on_private_message, _message(f"https://bit.ly/{path}"))
    assert reason in replies[0] and f"https://bit.ly/{path}" in replies[0]
    assert "未发现追踪参数" not in replies[0]


def test_private_message_says_how_many_links_were_skipped(replies):
    _run(botmod.on_private_message, _message(" ".join(f"https://example.com/{i}" for i in range(13))))
    assert "https://example.com/9" in replies[0] and "https://example.com/10" not in replies[0]
    assert "后面 3 个没有处理" in replies[0]


def test_skipped_note_survives_truncation():
    results = [botmod.LinkResult(u, u, False) for u in (f"https://example.com/{i}/" + "a" * 900 for i in range(10))]
    text = botmod.format_results(results, skipped=2)
    assert len(text) <= botmod.MAX_MESSAGE_LEN and "后面 2 个没有处理" in text


@pytest.mark.parametrize(
    "url", [BV, BV + "/?p=2", AV + "?p=1", "https://example.com/a?", "https://example.com/#", "https://example.com/a?x=1&",
            "https://bit.ly/gone"],
)
def test_group_stays_silent_without_tracking(replies, url):
    _run(botmod.on_group_message, _message(url, Chat.SUPERGROUP))
    assert replies == []


@pytest.mark.parametrize(
    "url, expected",
    [
        ("https://example.com/?utm_source=x", "https://example.com/"),
        (BV + "?vd_source=x", AV),
        ("https://bit.ly/ok", "https://example.com/?id=1"),
        ("https://www.google.com/url?q=https://example.com/a", "https://example.com/a"),
    ],
)
def test_group_replies_when_tracking_was_removed(replies, url, expected):
    _run(botmod.on_group_message, _message(url, Chat.SUPERGROUP))
    assert replies == [expected]


def test_clean_command(replies):
    target = _message("https://example.com/?utm_source=x", Chat.SUPERGROUP)
    _run(botmod.clean_command, _message("/clean", Chat.SUPERGROUP, reply_to=target))
    _run(botmod.clean_command, _message("/clean https://example.com/b?fbclid=x", Chat.SUPERGROUP))
    _run(botmod.clean_command, _message("/clean", Chat.SUPERGROUP))
    assert replies[:2] == ["https://example.com/", "https://example.com/b"]
    assert replies[2].startswith("用法")


def _inline(monkeypatch, text):
    answers = []

    async def answer(self, results, **kwargs):
        answers.append((results, kwargs["cache_time"]))

    monkeypatch.setattr(InlineQuery, "answer", answer)
    query = InlineQuery("1", User(1, "u", False), text, "")
    asyncio.run(botmod.inline_query(Update(1, inline_query=query), _context()))
    return answers[0]


def test_inline_query(monkeypatch):
    results, _ = _inline(monkeypatch, "bit.ly/ok")
    assert [r.input_message_content.message_text for r in results] == ["https://example.com/?id=1"]
    assert _inline(monkeypatch, "hello")[0] == []


@pytest.mark.parametrize("path", ["gone", "slow"])
def test_inline_failure_is_not_reported_as_clean(monkeypatch, path):
    results, cache_time = _inline(monkeypatch, f"https://bit.ly/{path}")
    assert "失败" in results[0].title and cache_time < 30


def test_inline_never_exceeds_the_message_limit():
    urls = ["https://example.com/" + c * 3000 for c in "ab"] + ["https://example.com/" + "c" * 5000]
    articles = botmod.inline_articles([botmod.LinkResult(u, u, False) for u in urls])
    assert [a.input_message_content.message_text for a in articles] == urls[:2]


def test_one_user_cannot_block_others():
    async def scenario():
        processor = FairUpdateProcessor(total=4, per_user=2)
        release, started = asyncio.Event(), []

        async def slow(name):
            started.append(name)
            await release.wait()

        def update(user_id):
            query = InlineQuery("1", User(user_id, "u", False), "x", "")
            return Update(1, inline_query=query)

        tasks = [asyncio.create_task(processor.process_update(update(1), slow(f"a{i}"))) for i in range(20)]
        tasks.append(asyncio.create_task(processor.process_update(update(2), slow("b"))))
        for _ in range(5):
            await asyncio.sleep(0)
        assert started == ["a0", "a1", "b"]
        release.set()
        await asyncio.gather(*tasks)
        assert len(started) == 21 and not processor._users  # 都处理完，不留下记录

    asyncio.run(scenario())


def test_total_limit_still_applies():
    async def scenario():
        processor = FairUpdateProcessor(total=2, per_user=2)
        running = peak = 0

        async def work():
            nonlocal running, peak
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0.01)
            running -= 1

        updates = [Update(1, inline_query=InlineQuery("1", User(i, "u", False), "x", "")) for i in range(6)]
        await asyncio.gather(*(processor.process_update(u, work()) for u in updates))
        assert peak == 2

    asyncio.run(scenario())


@pytest.fixture()
def restore_logging():
    names = ("", "httpx", "telegram", "httpcore")
    root = logging.getLogger()
    levels, handlers = {n: logging.getLogger(n).level for n in names}, root.handlers[:]
    root.handlers = []
    yield
    root.handlers = handlers
    for name, level in levels.items():
        logging.getLogger(name).setLevel(level)


def test_logging_levels(restore_logging):
    logging.getLogger().handlers = []  # pytest 自己的处理器会让 basicConfig 不生效
    botmod.configure_logging("", "1:x")  # .env 里写了空的 LOG_LEVEL=
    assert logging.getLogger().level == logging.INFO
    logging.getLogger().handlers = []
    botmod.configure_logging("debug", "1:x")
    assert logging.getLogger().level == logging.DEBUG
    # 这些日志会打印用户的整条消息和跳转地址
    assert not logging.getLogger("telegram.ext.Application").isEnabledFor(logging.DEBUG)
    assert not logging.getLogger("httpcore.http11").isEnabledFor(logging.DEBUG)
    with pytest.raises(SystemExit):
        botmod.configure_logging("loud", "1:x")


@pytest.mark.parametrize("ok, delay", [(True, botmod.CLEARURLS_REFRESH_SECONDS), (False, 600)])
def test_clearurls_retries_soon_after_a_failed_download(monkeypatch, ok, delay):
    sleeps = []

    async def sleep(seconds):
        sleeps.append(seconds)
        raise asyncio.CancelledError

    async def refresh(client):
        return ok

    monkeypatch.setattr(botmod.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(botmod._refresh_clearurls_forever(SimpleNamespace(refresh=refresh)))
    assert sleeps == [delay]
