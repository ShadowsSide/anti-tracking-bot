import asyncio

import httpx
import pytest

from anti_tracking_bot.pipeline import process_link
from anti_tracking_bot.resolver import (
    BlockedHostError,
    Resolver,
    default_host_validator,
    find_html_redirect,
    is_short_link,
)


async def allow_all(host, port):
    return None


def make_resolver(routes, requested=None, **kw):
    def handler(request: httpx.Request):
        url = str(request.url)
        if requested is not None:
            requested.append(url)
        if url not in routes:
            return httpx.Response(404)
        return routes[url]

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return Resolver(client, host_validator=kw.pop("host_validator", allow_all), **kw)


def run(coro):
    return asyncio.run(coro)


def test_is_short_link():
    assert is_short_link("https://b23.tv/abc")
    assert is_short_link("https://www.xhslink.com/a/x")
    assert is_short_link("https://www.reddit.com/r/python/s/AbCd")
    assert not is_short_link("https://www.bilibili.com/video/BV1")
    assert not is_short_link("https://notb23.tv/abc")


def test_stops_after_leaving_shortener():
    requested = []
    target = "https://www.bilibili.com/video/BV1xx411c7mD?share_source=copy&vd_source=x"
    r = make_resolver({"https://b23.tv/abc": httpx.Response(302, headers={"location": target})}, requested)
    result = run(r.resolve("https://b23.tv/abc"))
    assert result.url == target and result.error is None
    assert requested == ["https://b23.tv/abc"]  # 没有请求最终站点


def test_chained_shorteners_and_relative_location():
    routes = {
        "https://t.co/x": httpx.Response(301, headers={"location": "https://bit.ly/y"}),
        "https://bit.ly/y": httpx.Response(302, headers={"location": "/z"}),
        "https://bit.ly/z": httpx.Response(302, headers={"location": "https://example.com/?utm_source=t"}),
    }
    result = run(make_resolver(routes).resolve("https://t.co/x"))
    assert result.url == "https://example.com/?utm_source=t"
    assert result.redirects == 3


def test_html_js_redirect():
    body = "<html><script>var url = 'https://item.taobao.com/item.htm?id=42&spm=x';</script></html>"
    routes = {"https://m.tb.cn/h.abc": httpx.Response(200, html=body)}
    result = run(make_resolver(routes).resolve("https://m.tb.cn/h.abc"))
    assert result.url == "https://item.taobao.com/item.htm?id=42&spm=x"


def test_find_html_redirect_meta():
    body = '<meta http-equiv="refresh" content="0; url=https://a.com/?x=1&amp;y=2">'
    assert find_html_redirect(body, "https://s.id/q") == "https://a.com/?x=1&y=2"


def test_redirect_loop_limited():
    routes = {
        "https://bit.ly/a": httpx.Response(302, headers={"location": "https://bit.ly/b"}),
        "https://bit.ly/b": httpx.Response(302, headers={"location": "https://bit.ly/a"}),
    }
    result = run(make_resolver(routes, max_redirects=5).resolve("https://bit.ly/a"))
    assert result.error == "跳转次数过多"


def test_blocked_host_reports_error():
    async def deny(host, port):
        raise BlockedHostError(host)

    result = run(make_resolver({}, host_validator=deny).resolve("https://bit.ly/a"))
    assert result.error and "内网" in result.error


def test_timeout_reports_error():
    def handler(request):
        raise httpx.ConnectTimeout("boom", request=request)

    r = Resolver(httpx.AsyncClient(transport=httpx.MockTransport(handler)), host_validator=allow_all)
    result = run(r.resolve("https://bit.ly/a"))
    assert result.error == "请求超时" and result.url == "https://bit.ly/a"


@pytest.mark.parametrize("host", ["127.0.0.1", "10.0.0.5", "192.168.1.1", "169.254.169.254", "::1", "::ffff:127.0.0.1"])
def test_default_validator_blocks_private(host):
    with pytest.raises(BlockedHostError):
        run(default_host_validator(host, 443))


def test_default_validator_allows_public_ip():
    run(default_host_validator("1.1.1.1", 443))


def test_pipeline_end_to_end():
    target = "https://www.iesdouyin.com/share/video/7300000000000000001/?region=CN&u_code=x"
    r = make_resolver({"https://v.douyin.com/iAbC/": httpx.Response(302, headers={"location": target})})
    result = run(process_link("v.douyin.com/iAbC/", r))
    assert result.cleaned == "https://www.douyin.com/video/7300000000000000001"
    assert result.expanded and result.changed and result.error is None


def test_pipeline_no_resolve_for_normal_link():
    requested = []
    r = make_resolver({}, requested)
    result = run(process_link("https://example.com/?utm_source=a", r))
    assert result.cleaned == "https://example.com/"
    assert requested == []
