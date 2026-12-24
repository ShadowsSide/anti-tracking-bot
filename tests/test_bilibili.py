import asyncio

import httpx
import pytest

from anti_tracking_bot.bilibili import bv2av, canonical_video_url, find_bare_ids
from anti_tracking_bot.cleaner import clean_url
from anti_tracking_bot.pipeline import process_link
from anti_tracking_bot.resolver import Resolver, is_short_link


# 测试向量来自 tg-antibv-bot 的测试用例
@pytest.mark.parametrize(
    "bvid, aid",
    [("BV1Nt4y1D7pW", 626524324), ("BV1rZ421z71a", 1150234396), ("BV1L9Uoa9EUx", 111298867365120)],
)
def test_bv2av(bvid, aid):
    assert bv2av(bvid) == aid


@pytest.mark.parametrize("bad", ["BV1Nt4y1D7p", "BV1Nt4y1D7pWX", "BV1Nt4y1D7p0", "av123"])
def test_bv2av_rejects_invalid(bad):
    with pytest.raises(ValueError):
        bv2av(bad)


@pytest.mark.parametrize(
    "query, expected",
    [("?p=1", ""), ("?p=2", "?p=2"), ("?p=10", "?p=10"), ("?p=1&t=30", "?t=30"), ("?t=1", "?t=1")],
)
@pytest.mark.parametrize("video", ["BV1Nt4y1D7pW", "av626524324"])
def test_default_part_is_dropped(video, query, expected):
    base = "https://www.bilibili.com/video/"
    assert canonical_video_url(f"{base}{video}/{query}") == f"{base}av626524324/{expected}"


def test_p1_is_kept_outside_bilibili_videos():
    for url in ("https://example.com/video/x?p=1", "https://www.bilibili.com/read/cv123?p=1"):
        assert canonical_video_url(url) == url


def test_bv_url_to_av_keeps_query():
    assert (
        canonical_video_url("https://www.bilibili.com/video/BV11UBfBMEfQ/?p=2")
        == "https://www.bilibili.com/video/av115938833733639/?p=2"
    )
    assert canonical_video_url("https://example.com/video/BV11UBfBMEfQ") == "https://example.com/video/BV11UBfBMEfQ"
    assert canonical_video_url("https://www.bilibili.com/read/cv123") == "https://www.bilibili.com/read/cv123"


@pytest.mark.parametrize(
    "text, expected",
    [
        ("看这个 BV1Nt4y1D7pW 不错", ["https://www.bilibili.com/video/BV1Nt4y1D7pW"]),
        ("BV11UBfBMEfQ/?p=2", ["https://www.bilibili.com/video/BV11UBfBMEfQ?p=2"]),
        ("BV11UBfBMEfQ?p=2很好看", ["https://www.bilibili.com/video/BV11UBfBMEfQ?p=2"]),
        ("av116624887646402?t=1316", ["https://www.bilibili.com/video/av116624887646402?t=1316"]),
        ("看这个BV1Nt4y1D7pW，不错", ["https://www.bilibili.com/video/BV1Nt4y1D7pW"]),
        ("专栏cv12345。", ["https://www.bilibili.com/read/cv12345"]),
        ("av170001和BV1rZ421z71a", ["https://www.bilibili.com/video/av170001", "https://www.bilibili.com/video/BV1rZ421z71a"]),
        ("AV170001", ["https://www.bilibili.com/video/av170001"]),
        # 链接里的编号、普通单词里的字母都不算
        ("https://www.bilibili.com/video/BV1Nt4y1D7pW?p=1", []),
        ("https://x.com/?bvid=BV1Nt4y1D7pW", []),
        ("javascript nav123 cave99", []),
        # av/cv 至少 4 位数字：视频编码、OpenCV 之类的文字不算
        ("AV1 编码比 H.265 好", []),
        ("import cv2", []),
        ("我是CV1号选手", []),
        ("av１２３４５", []),
        ("av1234", ["https://www.bilibili.com/video/av1234"]),
    ],
)
def test_find_bare_ids(text, expected):
    assert find_bare_ids(text) == expected


@pytest.mark.parametrize(
    "raw, expected",
    [
        (
            "https://d.bilibili.com/download_app.html?bsource=x&schema=bilibili%3A%2F%2Fvideo%2F170001&preUrl=x",
            "https://www.bilibili.com/video/av170001",
        ),
        (
            "https://d.bilibili.com/download_app.html?preUrl=https%3A%2F%2Fwww.bilibili.com%2Fvideo%2FBV1Nt4y1D7pW%3Fshare_source%3Dcopy%26p%3D2",
            "https://www.bilibili.com/video/BV1Nt4y1D7pW?p=2",
        ),
        (
            "https://mall.bilibili.com/detail.html?itemsId=123&from=share&msource=x",
            "https://mall.bilibili.com/detail.html?itemsId=123",
        ),
        (
            "https://m.bilibili.com/topic-detail?topic_id=9&share_source=copy",
            "https://m.bilibili.com/topic-detail?topic_id=9",
        ),
        (
            "https://t.bilibili.com/vote/h5/index/#/result?vote_id=5&share_medium=android",
            "https://t.bilibili.com/vote/h5/index/#/result?vote_id=5&share_medium=android",
        ),
        (
            "https://t.bilibili.com/vote/h5/index?vote_id=5&share_medium=android",
            "https://t.bilibili.com/vote/h5/index?vote_id=5",
        ),
    ],
)
def test_bilibili_special_pages(raw, expected):
    assert clean_url(raw) == expected


def test_b23_wtf_is_short_link():
    assert is_short_link("https://b23.wtf/AbCdEf")


async def _allow(host, port):
    return None


def test_pipeline_b23_to_av():
    target = "https://www.bilibili.com/video/BV1Nt4y1D7pW/?share_source=copy_web&vd_source=x&t=30"
    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r: httpx.Response(302, headers={"location": target})
    ))
    resolver = Resolver(client, host_validator=_allow)
    result = asyncio.run(process_link("https://b23.tv/abc", resolver))
    assert result.cleaned == "https://www.bilibili.com/video/av626524324/?t=30"


def test_pipeline_bare_bv_and_clean_bv_link_become_av():
    resolver = Resolver(httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(404))),
                        host_validator=_allow)
    url = find_bare_ids("看这个BV1Nt4y1D7pW")[0]
    result = asyncio.run(process_link(url, resolver))
    assert result.cleaned == "https://www.bilibili.com/video/av626524324"
    assert result.changed
