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
