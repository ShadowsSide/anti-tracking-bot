"""把"展开短链 + 清理参数"串起来。"""

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass

from .bilibili import bv_url_to_av
from .cleaner import clean_url, normalize_url
from .resolver import Resolver


@dataclass
class LinkResult:
    original: str
    cleaned: str
    expanded: bool
    error: str | None = None

    @property
    def changed(self) -> bool:
        return self.cleaned != normalize_url(self.original)


async def process_link(raw: str, resolver: Resolver, timeout: float | None = None) -> LinkResult:
    """timeout：展开短链的总时限（秒），不传则用 Resolver 的默认值。"""
    url = normalize_url(raw)
    resolved, error = url, None
    if resolver.should_resolve(url):
        result = await resolver.resolve(url, timeout)
        resolved, error = result.url, result.error
    # 哔哩哔哩视频统一输出 av 号链接
    cleaned = bv_url_to_av(clean_url(resolved))
    return LinkResult(raw, cleaned, resolved != url, error)


async def process_links(raws: Iterable[str], resolver: Resolver, timeout: float | None = None) -> list[LinkResult]:
    # 各链接并行展开，所以 timeout 也就是整条消息的展开时限
    return list(await asyncio.gather(*(process_link(u, resolver, timeout) for u in raws)))
