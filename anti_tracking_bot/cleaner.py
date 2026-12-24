"""去除 URL 中的追踪参数（纯函数，不发网络请求）。"""

import re
from collections.abc import Callable
from urllib.parse import SplitResult, unquote_plus, urlsplit, urlunsplit

from .rules import GLOBAL_PARAMS, GLOBAL_PREFIXES, SITE_RULES

MAX_DEPTH = 5
_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")
_HTTP_RE = re.compile(r"^https?://", re.I)

# 兜底清理器（如 ClearURLs 规则），只用于 rules.py 未覆盖的站点
_fallback: Callable[[str], str] | None = None


def set_fallback(fn: Callable[[str], str] | None) -> None:
    global _fallback
    _fallback = fn


def normalize_url(raw: str) -> str:
    """去掉首尾空白，没有协议头的补上 https://。"""
    url = raw.strip()
    if not _SCHEME_RE.match(url):
        url = "https://" + url
    return url


def _host(parts: SplitResult) -> str:
    return (parts.hostname or "").lower().rstrip(".")


def _pairs(query: str):
    """按 & 拆分查询串，产出 (原始片段, 解码后的小写键, 解码后的值)。"""
    for pair in query.split("&"):
        if not pair:
            continue
        key, _, value = pair.partition("=")
        yield pair, unquote_plus(key).lower(), unquote_plus(value)


def _filter_query(query: str, should_drop: Callable[[str], bool]) -> str:
    # 保留原始片段而不是重新编码，避免改变未被删除参数的编码形式
    return "&".join(raw for raw, key, _ in _pairs(query) if not should_drop(key))


def _find_param(query: str, names: tuple) -> str | None:
    wanted = {n.lower() for n in names}
    for _, key, value in _pairs(query):
        if key in wanted and value:
            return value
    return None


def _is_global_tracker(key: str) -> bool:
    return key in GLOBAL_PARAMS or key.startswith(GLOBAL_PREFIXES)


def _clean_fragment(fragment: str) -> str:
    """处理形如 #utm_source=x&a=b 的片段；SPA 路由（含 /）和文本片段不动。"""
    if "=" not in fragment or "/" in fragment or fragment.startswith(":~:"):
        return fragment
    prefix = "?" if fragment.startswith("?") else ""
    cleaned = _filter_query(fragment.removeprefix("?"), _is_global_tracker)
    return prefix + cleaned if cleaned else ""


def same_link(a: str, b: str) -> bool:
    """两个链接是否只差写法：大小写、http/https、末尾的 / 和多余的 ? # &。"""
    return _comparison_key(a) == _comparison_key(b)


def _comparison_key(url: str) -> tuple:
    try:
        parts = urlsplit(url)
    except ValueError:
        return (url,)
    query, fragment = ("&".join(p for p in part.split("&") if p) for part in (parts.query, parts.fragment))
    return (parts.netloc.lower(), parts.path.rstrip("/"), query, fragment)


def clean_url(url: str) -> str:
    """返回去除追踪参数后的 URL。非 http(s) 链接原样返回。"""
    return _clean(normalize_url(url), 0)


def _clean(url: str, depth: int) -> str:
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    if parts.scheme.lower() not in ("http", "https"):
        return url

    host = _host(parts)
    rules = [r for r in SITE_RULES if r.matches(host, parts.path or "/")]

    if depth < MAX_DEPTH:
        for rule in rules:
            if rule.unwrap:
                target = _find_param(parts.query, rule.unwrap)
                if target and _HTTP_RE.match(target):
                    return _clean(target, depth + 1)
            if rule.rewrite:
                new = rule.rewrite(parts)
                if new and new != url:
                    return _clean(new, depth + 1)

    keep: frozenset | None = None
    remove: set = set()
    for rule in rules:
        if rule.keep is not None:
            keep = rule.keep if keep is None else keep | rule.keep
        remove |= rule.remove

    def should_drop(key: str) -> bool:
        if keep is not None:
            return key not in keep
        return key in remove or _is_global_tracker(key)

    query = _filter_query(parts.query, should_drop)
    fragment = _clean_fragment(parts.fragment)
    cleaned = urlunsplit((parts.scheme, parts.netloc, parts.path, query, fragment))

    if not rules and _fallback is not None:
        try:
            result = _fallback(cleaned)
        except Exception:  # 兜底规则出错不能影响主流程
            return cleaned
        if result != cleaned and depth < MAX_DEPTH:
            # 可能是解出的跳转目标，再走一遍自有规则
            return _clean(result, depth + 1)
        return result
    return cleaned
