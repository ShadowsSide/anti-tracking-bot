import asyncio
import time

import httpx
import pytest

from anti_tracking_bot.pipeline import process_link, process_links
from anti_tracking_bot.resolver import (
    BlockedHostError,
    Resolver,
    _new_client,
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


@pytest.mark.parametrize("host", ["127.0.0.1", "10.0.0.5", "192.168.1.1", "169.254.169.254", "::1", "::ffff:127.0.0.1",
                                  "::127.0.0.1", "64:ff9b::7f00:1", "224.0.0.1", "ff02::1"])
def test_default_validator_blocks_private(host):
    with pytest.raises(BlockedHostError):
        run(default_host_validator(host, 443))


@pytest.mark.parametrize("host", ["1.1.1.1", "2606:4700:4700::1111", "64:ff9b::101:101"])
def test_default_validator_allows_public_ip(host):
    run(default_host_validator(host, 443))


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


def test_total_timeout_stops_slow_server():
    # 服务器每 0.2 秒发 1 个字节：单次读超时（1 秒）永远不触发，只有总时限能停下来
    async def scenario():
        async def trickle(reader, writer):
            await reader.read(1000)
            try:
                for ch in b"HTTP/1.1 302 Found\r\nLocation: https://example.com/\r\n\r\n":
                    writer.write(bytes([ch]))
                    await writer.drain()
                    await asyncio.sleep(0.2)
            except ConnectionError:
                pass
            finally:
                writer.close()

        server = await asyncio.start_server(trickle, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        r = Resolver(resolve_all=True, timeout=1.0, total_timeout=0.8, host_validator=allow_all)
        try:
            return await asyncio.wait_for(r.resolve(f"http://127.0.0.1:{port}/x"), 5)
        finally:
            await r.aclose()
            server.close()

    result = run(scenario())
    assert result.error == "请求超时"
    assert result.url.startswith("http://127.0.0.1:")


def test_total_timeout_argument_overrides_default():
    async def slow(request):
        await asyncio.sleep(1)
        return httpx.Response(302, headers={"location": "https://example.com/"})

    r = Resolver(httpx.AsyncClient(transport=httpx.MockTransport(slow)), host_validator=allow_all)
    result = run(r.resolve("https://bit.ly/a", total_timeout=0.1))
    assert result.error == "请求超时" and result.url == "https://bit.ly/a"


@pytest.mark.parametrize("target", ["javascript:alert(1)", "tg://resolve?domain=x"])
def test_non_http_redirects_are_not_followed(target):
    routes = {
        "https://bit.ly/a": httpx.Response(302, headers={"location": target}),
        "https://m.tb.cn/h.x": httpx.Response(200, html=f'<meta http-equiv="refresh" content="0; url={target}">'),
    }
    r = make_resolver(routes)
    assert run(r.resolve("https://bit.ly/a")).url == "https://bit.ly/a"
    assert run(r.resolve("https://m.tb.cn/h.x")).url == "https://m.tb.cn/h.x"


def test_unwrapped_short_link_is_expanded():
    target = "https://www.bilibili.com/video/BV1Nt4y1D7pW/?share_source=copy"
    requested = []
    r = make_resolver({"https://b23.tv/abc": httpx.Response(302, headers={"location": target})}, requested)
    result = run(process_link("https://www.google.com/url?q=https://b23.tv/abc&sa=D", r))
    assert result.cleaned == "https://www.bilibili.com/video/av626524324/"
    assert requested == ["https://b23.tv/abc"]


@pytest.mark.parametrize(
    "body, expected",
    [
        ("""<meta http-equiv="refresh" content="0;url='https://a.com/x'">""", "https://a.com/x"),
        ('<meta content="0;url=https://a.com/x" http-equiv="refresh">', "https://a.com/x"),
        ("<META HTTP-EQUIV=Refresh CONTENT='0.5; URL=/x'>", "https://s.id/x"),
        ('<script>location.replace("/x")</script>', "https://s.id/x"),
        (r'<script>location.replace("https:\/\/a.com\/x")</script>', "https://a.com/x"),
        ('<script>window.location.href = "https://a.com/x"</script>', "https://a.com/x"),
        ('<meta http-equiv="content-type" content="0;url=https://a.com/x">', None),
        ('<script>var a = "/x"; nav.location = "home"</script>', None),
    ],
)
def test_html_redirect_variants(body, expected):
    assert find_html_redirect(body, "https://s.id/q") == expected


@pytest.mark.parametrize(
    "piece",
    ["<meta http-equiv=refresh ", "<meta", "<meta " + "a" * 1900 + ">", "<meta content=" + " " * 1900 + ">",
     'location="https://x', "location" + " " * 500, "var ", 'content="', "<meta content='" + "1" * 1900 + "'>"],
)
def test_html_redirect_search_is_fast_on_hostile_pages(piece):
    # 正则运行时事件循环停着，总时限也打断不了；原来 20 KB 就要十几秒
    body = (piece * (64 * 1024 // len(piece) + 1))[: 64 * 1024]
    start = time.perf_counter()
    find_html_redirect(body, "https://s.id/q")
    assert time.perf_counter() - start < 1


@pytest.mark.parametrize("status", [200, 403, 404, 500])
def test_short_link_without_redirect_is_an_error(status):
    r = make_resolver({"https://bit.ly/a": httpx.Response(status, html="x")})
    result = run(r.resolve("https://bit.ly/a"))
    assert result.url == "https://bit.ly/a" and str(status) in result.error


def test_strange_charset_does_not_break_other_links():
    response = httpx.Response(200, content=b"<html>", headers={"content-type": "text/html; charset=hex"})
    results = run(process_links(["https://s.id/a", "https://example.com/?utm_source=1"],
                                make_resolver({"https://s.id/a": response})))
    assert results[0].error and results[1].cleaned == "https://example.com/"


def test_unexpected_error_only_affects_its_own_link():
    class Broken(Resolver):
        async def resolve(self, url, total_timeout=None):
            raise RuntimeError("bug")

    results = run(process_links(["https://bit.ly/a", "https://example.com/?utm_source=1"], Broken()))
    assert results[0].error and results[0].cleaned == "https://bit.ly/a"
    assert results[1].cleaned == "https://example.com/" and results[1].error is None


def test_cookies_are_not_kept_between_users():
    seen = []

    def handler(request):
        seen.append(request.headers.get("cookie"))
        return httpx.Response(302, headers={"location": "https://example.com/", "set-cookie": "uid=a; Path=/"})

    async def scenario():
        async with _new_client(1.0, httpx.MockTransport(handler)) as client:
            r = Resolver(client, host_validator=allow_all)
            await r.resolve("https://bit.ly/a")
            await r.resolve("https://bit.ly/b")

    run(scenario())
    assert seen == [None, None]


def test_resolve_all_requests_the_cleaned_link():
    requested = []
    r = make_resolver({"https://example.com/?id=1": httpx.Response(200)}, requested, resolve_all=True)
    result = run(process_link("https://example.com/?utm_source=x&id=1", r))
    assert requested == ["https://example.com/?id=1"]
    assert result.cleaned == "https://example.com/?id=1" and result.error is None
