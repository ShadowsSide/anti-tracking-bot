import pytest

from anti_tracking_bot.bot import extract_urls_from_text, format_results
from anti_tracking_bot.pipeline import LinkResult


def test_extract_urls_from_share_text():
    text = "【某视频-哔哩哔哩】 https://b23.tv/AbCdEf，快来看！https://b23.tv/AbCdEf"
    assert extract_urls_from_text(text) == ["https://b23.tv/AbCdEf"]


def test_format_results_clean_and_error():
    results = [
        LinkResult("https://example.com/?utm_source=a", "https://example.com/", False),
        LinkResult("https://bit.ly/x", "https://bit.ly/x", False, "请求超时"),
    ]
    text = format_results(results)
    assert "https://example.com/" in text
    assert "请求超时" in text
    assert "未发现追踪参数" not in text


def test_format_results_nothing_changed():
    text = format_results([LinkResult("https://example.com/", "https://example.com/", False)])
    assert text.endswith("✅ 未发现追踪参数")


def _message(text, url_spans=()):
    import datetime

    from telegram import Chat, Message, MessageEntity

    entities = [MessageEntity(MessageEntity.URL, offset, length) for offset, length in url_spans]
    return Message(
        message_id=1,
        date=datetime.datetime.now(datetime.UTC),
        chat=Chat(id=1, type=Chat.PRIVATE),
        text=text,
        entities=entities,
    )


def test_extract_urls_with_bare_ids():
    from anti_tracking_bot.bot import extract_urls

    url = "https://www.bilibili.com/video/BV1Nt4y1D7pW?p=1"
    msg = _message(f"{url} 还有BV1rZ421z71a", [(0, len(url))])
    assert extract_urls(msg) == [url, "https://www.bilibili.com/video/BV1rZ421z71a"]
    # 群组自动清理不处理裸编号
    assert extract_urls(msg, bare_ids=False) == [url]


def test_extract_urls_from_text_trims_trailing_punctuation():
    text = "(see https://b23.tv/abc). and https://bit.ly/x, https://en.wikipedia.org/wiki/Foo_(bar)!"
    assert extract_urls_from_text(text) == [
        "https://b23.tv/abc",
        "https://bit.ly/x",
        "https://en.wikipedia.org/wiki/Foo_(bar)",
    ]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("https://b23.tv/abc看这个", ["https://b23.tv/abc"]),
        ("https://b23.tv/abc（推荐）", ["https://b23.tv/abc"]),
        ("https://b23.tv/abc：好看", ["https://b23.tv/abc"]),
        ("看b23.tv/abc", ["b23.tv/abc"]),
        ("https://zh.wikipedia.org/wiki/中文", ["https://zh.wikipedia.org/wiki/中文"]),
        ("https://b23.tv/a https://a.com/?u=b23.tv/b", ["https://b23.tv/a", "https://a.com/?u=b23.tv/b"]),
        ("a@b.com/x tg://b23.tv/x hello.txt 1.5/2", []),
    ],
)
def test_extract_urls_from_inline_text(text, expected):
    assert extract_urls_from_text(text) == expected


def test_format_results_truncates_on_line_boundary():
    from anti_tracking_bot.bot import MAX_MESSAGE_LEN

    urls = [f"https://example.com/{i}/" + "a" * 900 for i in range(10)]
    text = format_results([LinkResult(u, u, False) for u in urls])
    assert len(text.encode("utf-16-le")) // 2 <= MAX_MESSAGE_LEN
    lines = text.split("\n")
    assert all(line in urls for line in lines[:-1])
    assert lines[-1].startswith("…")


def test_format_results_counts_utf16():
    from anti_tracking_bot.bot import MAX_MESSAGE_LEN

    # 每个 emoji 在 UTF-16 里占 2 个码元：3000 个字符已超过 Telegram 的上限
    url = "https://example.com/" + "😀" * 3000
    text = format_results([LinkResult(url, url, False)])
    assert len(text.encode("utf-16-le")) // 2 <= MAX_MESSAGE_LEN


def test_inline_articles_dedupe_by_cleaned_url():
    from anti_tracking_bot.bot import inline_articles

    results = [
        LinkResult("https://youtu.be/abc?si=1", "https://youtu.be/abc", False),
        LinkResult("https://youtu.be/abc?si=2", "https://youtu.be/abc", False),
    ]
    articles = inline_articles(results)
    assert len(articles) == 1
    two = inline_articles([*results, LinkResult("https://a.com/", "https://a.com/", False)])
    ids = [a.id for a in two]
    assert len(two) == 3 and len(set(ids)) == 3


def _url_message(chat_type, text="https://example.com/?utm_source=x"):
    import datetime

    from telegram import Chat, Message, MessageEntity, User

    return Message(
        message_id=1,
        date=datetime.datetime.now(datetime.UTC),
        chat=Chat(id=-100 if chat_type != Chat.PRIVATE else 1, type=chat_type),
        text=text,
        entities=[MessageEntity(MessageEntity.URL, 0, len(text))] if text.startswith("http") else [],
        from_user=User(id=1, first_name="u", is_bot=False),
    )


def test_edited_messages_are_ignored(monkeypatch):
    from telegram import Chat, Update
    from telegram.ext import MessageHandler

    from anti_tracking_bot.bot import build_application

    monkeypatch.setenv("GROUP_AUTO_CLEAN", "true")
    app = build_application("123456:FAKE")
    handlers = [h for h in app.handlers[0] if isinstance(h, MessageHandler)]
    assert len(handlers) == 2
    for chat_type in (Chat.PRIVATE, Chat.SUPERGROUP):
        msg = _url_message(chat_type)
        assert any(h.check_update(Update(1, message=msg)) for h in handlers)
        assert not any(h.check_update(Update(2, edited_message=msg)) for h in handlers)


def test_on_error_replies_in_private_and_commands_only(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from telegram import Chat, Message, Update

    from anti_tracking_bot.bot import ERROR_TEXT, on_error

    reply = AsyncMock()
    monkeypatch.setattr(Message, "reply_text", reply)
    context = SimpleNamespace(error=RuntimeError("boom"))

    asyncio.run(on_error(Update(1, message=_url_message(Chat.PRIVATE)), context))
    asyncio.run(on_error(Update(2, message=_url_message(Chat.SUPERGROUP, "/clean x")), context))
    assert reply.await_count == 2 and reply.await_args.args[0] == ERROR_TEXT
    # 群组自动清理出错时不回复
    asyncio.run(on_error(Update(3, message=_url_message(Chat.SUPERGROUP)), context))
    asyncio.run(on_error(None, context))
    assert reply.await_count == 2
