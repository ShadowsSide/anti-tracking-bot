"""展开短链接：手动逐跳跟随重定向，每一跳都校验目标主机。"""

import asyncio
import html
import ipaddress
import logging
import re
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from http.cookiejar import CookieJar, DefaultCookiePolicy
from urllib.parse import urljoin, urlsplit

import httpx

from .rules import SHORT_PATH_RULES, SHORTENER_HOSTS, host_matches

log = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# 部分短链（如淘宝 m.tb.cn）不返回 3xx，而是在 HTML/JS 里跳转
# 网页内容由对方控制，正则运行时整个事件循环都停着：下面的写法都保证耗时随长度线性增长。
# 标签里不允许出现 <，并限制长度，避免一长串 <meta 反复回溯
_META_TAG_RE = re.compile(r"<meta\b([^<>]{0,2000})>", re.I)
_ATTR_RE = re.compile(r"(?<![\w-])(http-equiv|content)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s\"']+))", re.I)
_REFRESH_RE = re.compile(r"[\d.]+\s*[;,]\s*url\s*=\s*[\"']?([^\"'\s]+)", re.I)
# JS 字符串里的斜杠可能写成 \/
_JS_URL = r"https?:\\?/\\?/[^\"']+"
_JS_REDIRECT_PATTERNS = (
    re.compile(rf"\bvar\s+url\s*=\s*[\"']({_JS_URL})[\"']", re.I),
    re.compile(rf"location\.(?:replace|assign)\(\s*[\"']({_JS_URL}|\\?/[^\"']+)[\"']", re.I),
    re.compile(rf"location(?:\.href)?\s*=\s*[\"']({_JS_URL})[\"']", re.I),
)

_HTTP_RE = re.compile(r"^https?://", re.I)

HostValidator = Callable[[str, int], Awaitable[None]]


class BlockedHostError(Exception):
    """目标主机解析到内网/保留地址，拒绝请求（防 SSRF）。"""


class NoRedirectError(Exception):
    """短链没有给出跳转地址（已失效、被拦截等）。"""


@dataclass
class ResolveResult:
    url: str
    redirects: int
    error: str | None = None


def is_short_link(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    host = (parts.hostname or "").lower().rstrip(".")
    if any(host_matches(host, d) for d in SHORTENER_HOSTS):
        return True
    path = parts.path or "/"
    return any(
        any(host_matches(host, d) for d in domains) and pattern.search(path)
        for domains, pattern in SHORT_PATH_RULES
    )


# 后 32 位是 IPv4 地址的 IPv6 网段：NAT64（只有 IPv6 的服务器用它访问 IPv4 网站，不能整段拒绝）、IPv4 兼容地址
_EMBEDDED_IPV4_NETS = (ipaddress.IPv6Network("64:ff9b::/96"), ipaddress.IPv6Network("::/96"))


def _check_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> None:
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        elif any(ip in net for net in _EMBEDDED_IPV4_NETS):
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    # 组播地址的 is_global 可能为真
    if not ip.is_global or ip.is_multicast:
        raise BlockedHostError(str(ip))


async def default_host_validator(host: str, port: int) -> None:
    try:
        _check_ip(ipaddress.ip_address(host))
        return
    except ValueError:
        pass  # 不是 IP 字面量，走 DNS
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not infos:
        raise BlockedHostError(host)
    for info in infos:
        _check_ip(ipaddress.ip_address(info[4][0].split("%", 1)[0]))


def _http_only(url: str) -> str | None:
    """下一跳只接受 http(s)：javascript:、tg:// 等不能当作展开结果返回给用户。"""
    return url if _HTTP_RE.match(url) else None


def find_html_redirect(body: str, base_url: str) -> str | None:
    for tag in _META_TAG_RE.finditer(body):
        attrs = {m[1].lower(): html.unescape(m[2] or m[3] or m[4] or "") for m in _ATTR_RE.finditer(tag[1])}
        if attrs.get("http-equiv", "").strip().lower() == "refresh":
            m = _REFRESH_RE.match(attrs.get("content", "").strip())
            if m:
                return _http_only(urljoin(base_url, m[1]))
    for pattern in _JS_REDIRECT_PATTERNS:
        m = pattern.search(body)
        if m:
            return _http_only(urljoin(base_url, html.unescape(m[1].replace("\\/", "/"))))
    return None


def _new_client(timeout: float, transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=timeout,
        follow_redirects=False,
        headers={"User-Agent": USER_AGENT, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"},
        # 所有用户共用这个客户端：不收任何 Cookie，免得短链网站把不同用户的访问关联起来
        cookies=CookieJar(DefaultCookiePolicy(allowed_domains=[])),
        # 默认只有 100 个连接，多条消息同时展开时会互相等
        limits=httpx.Limits(max_connections=400, max_keepalive_connections=20),
        transport=transport,
    )


class Resolver:
    def __init__(
        self,
        client: httpx.AsyncClient | None = None,
        *,
        resolve_all: bool = False,
        max_redirects: int = 8,
        timeout: float = 8.0,
        total_timeout: float = 15.0,
        max_body: int = 64 * 1024,
        host_validator: HostValidator = default_host_validator,
    ) -> None:
        self._own_client = client is None
        self._client = client or _new_client(timeout)
        self.resolve_all = resolve_all
        self.max_redirects = max_redirects
        self.total_timeout = total_timeout
        self.max_body = max_body
        self._validate = host_validator

    async def aclose(self) -> None:
        if self._own_client:
            await self._client.aclose()

    def should_resolve(self, url: str) -> bool:
        return self.resolve_all or is_short_link(url)

    async def resolve(self, url: str, total_timeout: float | None = None) -> ResolveResult:
        """展开短链。total_timeout（默认取构造参数）限制整个过程，包括 DNS 解析和所有跳转：
        httpx 的 timeout 只管单次读写，对方一点点地发数据就能一直拖住。"""
        state = ResolveResult(url, 0)
        try:
            async with asyncio.timeout(total_timeout or self.total_timeout):
                return await self._resolve(url, state)
        except TimeoutError:
            return ResolveResult(state.url, state.redirects, "请求超时")

    async def _resolve(self, url: str, state: ResolveResult) -> ResolveResult:
        current = url
        for redirects in range(self.max_redirects + 1):
            state.url, state.redirects = current, redirects
            # 默认模式下，一旦跳出短链域名就停止，不去请求最终站点
            if redirects > 0 and not self.should_resolve(current):
                return ResolveResult(current, redirects)
            try:
                next_url = await self._step(current)
            except BlockedHostError:
                return ResolveResult(current, redirects, "目标地址为内网或保留地址，已拒绝")
            except httpx.TimeoutException:
                return ResolveResult(current, redirects, "请求超时")
            except NoRedirectError as e:
                return ResolveResult(current, redirects, str(e))
            except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError) as e:
                log.debug("resolve failed: %s", type(e).__name__)  # 异常内容可能带用户的链接
                return ResolveResult(current, redirects, "请求失败")
            if not next_url or next_url == current:
                return ResolveResult(current, redirects)
            current = next_url
        return ResolveResult(current, self.max_redirects, "跳转次数过多")

    async def _step(self, url: str) -> str | None:
        """请求一次，返回下一跳地址；没有下一跳返回 None，短链没有下一跳则抛 NoRedirectError。"""
        parts = urlsplit(url)
        scheme = parts.scheme.lower()
        if scheme not in ("http", "https") or not parts.hostname:
            return None
        port = parts.port or (443 if scheme == "https" else 80)
        await self._validate(parts.hostname, port)

        next_url = None
        async with self._client.stream("GET", url) as resp:
            if resp.is_redirect:
                location = resp.headers.get("location", "").strip()
                next_url = _http_only(urljoin(url, location)) if location else None
            elif resp.is_success and "html" in resp.headers.get("content-type", "") and is_short_link(url):
                next_url = find_html_redirect(await self._read_limited(resp), url)
        if (not next_url or next_url == url) and is_short_link(url):
            raise NoRedirectError(f"没有找到跳转地址，HTTP {resp.status_code}")
        return next_url

    async def _read_limited(self, resp: httpx.Response) -> str:
        chunks, size = [], 0
        async for chunk in resp.aiter_bytes():
            chunks.append(chunk)
            size += len(chunk)
            if size >= self.max_body:
                break
        data = b"".join(chunks)[: self.max_body]
        try:
            return data.decode(resp.encoding or "utf-8", errors="replace")
        except LookupError:  # 对方声明了 hex、rot13 这类不是文字编码的 charset
            return data.decode("utf-8", errors="replace")
