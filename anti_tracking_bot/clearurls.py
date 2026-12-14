"""ClearURLs 规则兜底。

规则库来自 https://github.com/ClearURLs/Rules（LGPL-3.0），运行时下载并缓存到本地，
不随本仓库分发。只在 rules.py 没有覆盖的站点上使用。
"""

import json
import logging
import re
from pathlib import Path
from re import Pattern
from urllib.parse import unquote, urlsplit, urlunsplit

import httpx

log = logging.getLogger(__name__)

DEFAULT_RULES_URL = "https://raw.githubusercontent.com/ClearURLs/Rules/master/data.min.json"
_HTTP_RE = re.compile(r"^https?://", re.I)
# 格式能解析但结构不对的规则数据会抛出这些异常
_BAD_DATA_ERRORS = (ValueError, KeyError, TypeError, AttributeError)


def _compile(patterns, flags=re.I) -> list[Pattern]:
    out = []
    for p in patterns or ():
        try:
            out.append(re.compile(p, flags))
        except re.error:
            log.debug("skip invalid ClearURLs regex: %s", p)
    return out


class _Provider:
    __slots__ = ("name", "url_pattern", "exceptions", "rules", "raw_rules", "redirections")

    def __init__(self, name: str, data: dict) -> None:
        self.name = name
        self.url_pattern = re.compile(data["urlPattern"], re.I)
        self.exceptions = _compile(data.get("exceptions"))
        # ClearURLs 的参数规则要求整个参数名匹配
        self.rules = _compile([f"(?:{r})" for r in data.get("rules") or ()])
        self.raw_rules = _compile(data.get("rawRules"))
        self.redirections = _compile(data.get("redirections"))

    def applies(self, url: str) -> bool:
        return bool(self.url_pattern.search(url)) and not any(e.search(url) for e in self.exceptions)

    def drops(self, key: str) -> bool:
        return any(r.fullmatch(key) for r in self.rules)


def _filter_params(part: str, providers: list[_Provider]) -> str:
    kept = []
    for pair in part.split("&"):
        if not pair:
            continue
        key = unquote(pair.partition("=")[0])
        if not any(p.drops(key) for p in providers):
            kept.append(pair)
    return "&".join(kept)


class ClearURLsRules:
    def __init__(self, providers: list[_Provider]) -> None:
        self.providers = providers

    def __len__(self) -> int:
        return len(self.providers)

    @classmethod
    def from_dict(cls, data: dict) -> ClearURLsRules:
        providers = []
        for name, spec in (data.get("providers") or {}).items():
            if spec.get("completeProvider"):
                continue  # 整站拦截类规则，对清理链接没有意义
            try:
                providers.append(_Provider(name, spec))
            except (KeyError, re.error, TypeError):
                log.debug("skip invalid ClearURLs provider: %s", name)
        if not providers:
            raise ValueError("ClearURLs 规则为空或格式不对")
        return cls(providers)

    def apply(self, url: str) -> str:
        """返回清理后的 URL；如果命中跳转页规则，返回解出的目标地址。"""
        matched = [p for p in self.providers if p.applies(url)]
        if not matched:
            return url
        for p in matched:
            for r in p.redirections:
                m = r.match(url)
                if m and m.groups() and m.group(1):
                    target = unquote(m.group(1))
                    if _HTTP_RE.match(target):
                        return target
        for p in matched:
            for r in p.raw_rules:
                url = r.sub("", url)
        try:
            parts = urlsplit(url)
        except ValueError:
            return url
        query = _filter_params(parts.query, matched)
        fragment = parts.fragment
        if "=" in fragment and "/" not in fragment:
            fragment = _filter_params(fragment, matched)
        return urlunsplit((parts.scheme, parts.netloc, parts.path, query, fragment))


class ClearURLsStore:
    """下载、缓存、定期刷新规则；失败时继续用旧规则或本地缓存。"""

    def __init__(self, cache_path: Path, url: str = DEFAULT_RULES_URL) -> None:
        self.cache_path = cache_path
        self.url = url
        self.rules: ClearURLsRules | None = None

    def load_cache(self) -> bool:
        try:
            self.rules = ClearURLsRules.from_dict(json.loads(self.cache_path.read_text("utf-8")))
            log.info("Loaded %d ClearURLs providers from cache", len(self.rules))
            return True
        except (OSError, *_BAD_DATA_ERRORS) as e:
            log.info("No usable ClearURLs cache: %s", e)
            return False

    async def refresh(self, client: httpx.AsyncClient) -> bool:
        try:
            resp = await client.get(self.url, timeout=20.0)
            resp.raise_for_status()
            data = resp.json()
            rules = ClearURLsRules.from_dict(data)
        except (httpx.HTTPError, *_BAD_DATA_ERRORS) as e:
            log.warning("ClearURLs rules refresh failed: %s", e)
            return False
        self.rules = rules
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(json.dumps(data), "utf-8")
        except OSError as e:
            log.warning("Cannot write ClearURLs cache: %s", e)
        log.info("Refreshed %d ClearURLs providers", len(rules))
        return True

    def apply(self, url: str) -> str:
        return self.rules.apply(url) if self.rules else url
