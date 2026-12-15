"""展开短链接：手动逐跳跟随重定向，每一跳都校验目标主机。"""

import asyncio
import html
import ipaddress
import logging
import re
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx

from .rules import SHORT_PATH_RULES, SHORTENER_HOSTS, host_matches

log = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# 部分短链（如淘宝 m.tb.cn）不返回 3xx，而是在 HTML/JS 里跳转
_HTML_REDIRECT_PATTERNS = (
    re.compile(
        r"<meta[^>]+http-equiv=[\"']?refresh[\"']?[^>]*content=[\"']?\s*\d+\s*;\s*url=([^\"'>\s]+)",
        re.I,
    ),
    re.compile(r"\bvar\s+url\s*=\s*[\"'](https?://[^\"']+)[\"']", re.I),
    re.compile(r"location\.replace\(\s*[\"'](https?://[^\"']+)[\"']", re.I),
    re.compile(r"(?:window\.)?location(?:\.href)?\s*=\s*[\"'](https?://[^\"']+)[\"']", re.I),
)

_HTTP_RE = re.compile(r"^https?://", re.I)

HostValidator = Callable[[str, int], Awaitable[None]]


class BlockedHostError(Exception):
    """目标主机解析到内网/保留地址，拒绝请求（防 SSRF）。"""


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


def _check_ip(ip: ipaddress._BaseAddress) -> None:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if not ip.is_global:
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
    for pattern in _HTML_REDIRECT_PATTERNS:
        m = pattern.search(body)
        if m:
            return _http_only(urljoin(base_url, html.unescape(m.group(1))))
    return None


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
        self._client = client or httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=False,
            headers={"User-Agent": USER_AGENT, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"},
        )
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
            except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError) as e:
                log.debug("resolve failed: %r", e)
                return ResolveResult(current, redirects, "请求失败")
            if not next_url or next_url == current:
                return ResolveResult(current, redirects)
            current = next_url
        return ResolveResult(current, self.max_redirects, "跳转次数过多")

    async def _step(self, url: str) -> str | None:
        """请求一次，返回下一跳地址；没有下一跳返回 None。"""
        parts = urlsplit(url)
        scheme = parts.scheme.lower()
        if scheme not in ("http", "https") or not parts.hostname:
            return None
        port = parts.port or (443 if scheme == "https" else 80)
        await self._validate(parts.hostname, port)

        async with self._client.stream("GET", url) as resp:
            if resp.is_redirect:
                location = resp.headers.get("location", "").strip()
                return _http_only(urljoin(url, location)) if location else None
            ctype = resp.headers.get("content-type", "")
            if resp.is_success and "html" in ctype and is_short_link(url):
                body = await self._read_limited(resp)
                return find_html_redirect(body, url)
        return None

    async def _read_limited(self, resp: httpx.Response) -> str:
        chunks, size = [], 0
        async for chunk in resp.aiter_bytes():
            chunks.append(chunk)
            size += len(chunk)
            if size >= self.max_body:
                break
        data = b"".join(chunks)[: self.max_body]
        return data.decode(resp.encoding or "utf-8", errors="replace")
