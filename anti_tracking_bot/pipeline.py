"""把"展开短链 + 清理参数"串起来。"""

import asyncio
import logging
from collections.abc import Iterable
from dataclasses import dataclass

from .bilibili import canonical_video_url
from .cleaner import clean_url, normalize_url, same_link
from .resolver import Resolver, is_short_link

log = logging.getLogger(__name__)


@dataclass
class LinkResult:
    original: str
    cleaned: str
    expanded: bool
    error: str | None = None
    # 真的删了参数、解了跳转页或展开了短链；只有 BV 转 av、去掉 p=1、去掉多余的 ? 等写法变化时为 False
    tracking_removed: bool = False

    @property
    def changed(self) -> bool:
        return self.cleaned != normalize_url(self.original)


async def process_link(raw: str, resolver: Resolver, timeout: float | None = None) -> LinkResult:
    """timeout：展开短链的总时限（秒），不传则用 Resolver 的默认值。"""
    url = normalize_url(raw)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + (timeout or resolver.total_timeout)
    # 短链按原样请求；其他链接先清理再请求（RESOLVE_ALL），不把追踪参数发给目标网站
    start = url if is_short_link(url) else clean_url(url)
    resolved, error = start, None
    if resolver.should_resolve(start):
        result = await resolver.resolve(start, timeout)
        resolved, error = result.url, result.error
    cleaned = clean_url(resolved)
    # 短链展开后是跳转页，里面又是短链（如 bit.ly → google.com/url?q=https://b23.tv/x）：再展开一次
    if error is None and is_short_link(cleaned) and not is_short_link(resolved):
        # 两次展开共用一个时限
        result = await resolver.resolve(cleaned, max(deadline - loop.time(), 0.1))
        resolved, error = result.url, result.error
        cleaned = clean_url(resolved)
    # 哔哩哔哩视频统一输出不带 p=1 的 av 号链接
    return LinkResult(
        raw, canonical_video_url(cleaned), resolved != start, error, tracking_removed=not same_link(cleaned, url),
    )


async def _process_link_safe(raw: str, resolver: Resolver, timeout: float | None) -> LinkResult:
    """一个链接出现意外错误时，不影响同一条消息里的其他链接。"""
    try:
        return await process_link(raw, resolver, timeout)
    except Exception:
        log.exception("Processing a link failed")
        return LinkResult(raw, normalize_url(raw), False, "处理出错")


async def process_links(raws: Iterable[str], resolver: Resolver, timeout: float | None = None) -> list[LinkResult]:
    # 各链接并行展开，所以 timeout 也就是整条消息的展开时限
    return list(await asyncio.gather(*(_process_link_safe(u, resolver, timeout) for u in raws)))
