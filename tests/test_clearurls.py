import asyncio
import json

import httpx
import pytest

from anti_tracking_bot import cleaner
from anti_tracking_bot.clearurls import ClearURLsRules, ClearURLsStore

# 仿照 ClearURLs data.min.json 格式的小样本
SAMPLE = {
    "providers": {
        "globalRules": {
            "urlPattern": ".*",
            "completeProvider": False,
            "rules": ["(?:%3F)?utm(?:_[a-z_]*)?", "(?:%3F)?ga_[a-z_]+"],
            "exceptions": [r"^https?://[^/]*\.example-exception\.com"],
        },
        "shop.test": {
            "urlPattern": r"^https?://(?:[a-z0-9-]+\.)*shop\.test",
            "rules": ["trk_[a-z]+", "affid"],
            "rawRules": [r"/ref=[^/?]*"],
        },
        "jump.test": {
            "urlPattern": r"^https?://jump\.test",
            "redirections": [r"^https?://jump\.test/go\?to=([^&]*)"],
        },
        "blocked.test": {"urlPattern": r"^https?://blocked\.test", "completeProvider": True},
        "broken": {"urlPattern": "(unclosed"},
    }
}


@pytest.fixture()
def rules():
    return ClearURLsRules.from_dict(SAMPLE)


def test_skips_complete_and_invalid_providers(rules):
    assert {p.name for p in rules.providers} == {"globalRules", "shop.test", "jump.test"}


def test_site_rules_and_raw_rules(rules):
    url = "https://www.shop.test/item/ref=abc?id=1&trk_src=x&affid=9&ga_foo=1"
    assert rules.apply(url) == "https://www.shop.test/item?id=1"


def test_param_name_must_match_fully(rules):
    assert rules.apply("https://www.shop.test/?affid2=1") == "https://www.shop.test/?affid2=1"


def test_redirection(rules):
    assert rules.apply("https://jump.test/go?to=https%3A%2F%2Fa.com%2Fx") == "https://a.com/x"


def test_exception(rules):
    url = "https://www.example-exception.com/?utm_source=x"
    assert rules.apply(url) == url


def test_empty_rules_rejected():
    with pytest.raises(ValueError):
        ClearURLsRules.from_dict({"providers": {}})


@pytest.fixture()
def fallback(rules):
    cleaner.set_fallback(rules.apply)
    yield
    cleaner.set_fallback(None)


def test_fallback_only_for_uncovered_sites(fallback):
    # rules.py 未覆盖：走 ClearURLs
    assert cleaner.clean_url("https://shop.test/p?id=1&affid=9") == "https://shop.test/p?id=1"
    # rules.py 已覆盖（B 站）：不走 ClearURLs，affid 不在自有规则里，所以保留
    assert (
        cleaner.clean_url("https://space.bilibili.com/1?affid=9&spm_id_from=x")
        == "https://space.bilibili.com/1?affid=9"
    )


def test_fallback_redirect_is_recleaned(fallback):
    url = "https://jump.test/go?to=https%3A%2F%2Fwww.bilibili.com%2Fvideo%2FBV1%3Fvd_source%3Dx%26p%3D2"
    assert cleaner.clean_url(url) == "https://www.bilibili.com/video/BV1?p=2"


def test_fallback_error_does_not_break_cleaning():
    def boom(url):
        raise RuntimeError("bad rule")

    cleaner.set_fallback(boom)
    try:
        assert cleaner.clean_url("https://a.test/?utm_source=x&id=1") == "https://a.test/?id=1"
    finally:
        cleaner.set_fallback(None)


def test_store_refresh_writes_cache_and_falls_back(tmp_path):
    cache = tmp_path / "c" / "rules.json"
    ok = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=SAMPLE)))
    bad = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500)))

    store = ClearURLsStore(cache, "https://rules.test/data.json")
    assert asyncio.run(store.refresh(ok)) is True
    assert json.loads(cache.read_text())["providers"]

    store2 = ClearURLsStore(cache, "https://rules.test/data.json")
    assert asyncio.run(store2.refresh(bad)) is False
    assert store2.load_cache() is True
    assert store2.apply("https://shop.test/?affid=1") == "https://shop.test/"


@pytest.mark.parametrize(
    "payload",
    [
        {"providers": "not-a-dict"},
        {"providers": {"x": "not-a-dict"}},
        {"providers": {"x": {"urlPattern": None}}},
        [1, 2, 3],
    ],
)
def test_malformed_rules_do_not_raise(tmp_path, payload):
    cache = tmp_path / "rules.json"
    cache.write_text(json.dumps(payload))
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=payload)))
    store = ClearURLsStore(cache, "https://rules.test/data.json")
    assert store.load_cache() is False
    assert asyncio.run(store.refresh(client)) is False
    assert store.apply("https://shop.test/?affid=1") == "https://shop.test/?affid=1"
