"""追踪参数规则表。

参数名一律按小写比较。新增站点时只需要在这里加规则，不用改清理逻辑。
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from re import Pattern
from urllib.parse import SplitResult, parse_qsl, urlunsplit


def _set(*names: str) -> frozenset:
    return frozenset(n.lower() for n in names)


def host_matches(host: str, domain: str) -> bool:
    """host 等于 domain 或是它的子域名。"""
    return host == domain or host.endswith("." + domain)


# ---------------------------------------------------------------------------
# 全站通用的追踪参数
# ---------------------------------------------------------------------------

GLOBAL_PREFIXES = ("utm_", "pk_", "mtm_", "hsa_", "matomo_", "piwik_", "stm_")

GLOBAL_PARAMS = _set(
    # 广告点击 ID
    "gclid", "gclsrc", "dclid", "gbraid", "wbraid", "gad_source", "gad_campaignid",
    "_ga", "_gl", "fbclid", "msclkid", "yclid", "ysclid", "twclid", "ttclid",
    "li_fat_id", "epik", "rdt_cid", "sccid", "irclickid", "igshid", "igsh",
    # 邮件营销 / CRM
    "mc_cid", "mc_eid", "_hsenc", "_hsmi", "__hssc", "__hstc", "__hsfp",
    "hsctatracking", "mkt_tok", "oly_anon_id", "oly_enc_id", "vero_conv", "vero_id",
    "wickedid", "_openstat", "rb_clickid", "s_cid",
    # 国内常见分享参数
    "spm", "scm", "spm_id_from", "from_spmid", "vd_source",
    "share_source", "share_medium", "share_plat", "share_session_id", "share_tag",
    "share_from", "xhsshare", "share_from_user_hidden",
)


# ---------------------------------------------------------------------------
# 站点规则
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SiteRule:
    """某个站点（可选：某类路径）的清理规则。

    - keep:    白名单。设置后只保留这些参数，其余全部删除（空集合 = 删掉全部查询参数）。
    - remove:  在全局黑名单之外额外删除的参数。
    - unwrap:  跳转页（如 google.com/url?q=...），从这些参数里取出真实地址。
    - rewrite: 返回规范化后的新地址（如 Amazon 只保留 /dp/ASIN），返回 None 表示不改写。
    """

    domains: tuple
    path: Pattern | None = None
    keep: frozenset | None = None
    remove: frozenset = frozenset()
    unwrap: tuple = ()
    rewrite: Callable[[SplitResult], str | None] | None = None

    def matches(self, host: str, path: str) -> bool:
        if not any(host_matches(host, d) for d in self.domains):
            return False
        return self.path is None or bool(self.path.search(path))


_AMAZON_ASIN = re.compile(
    r"/(?:dp|gp/product|gp/aw/d|o/ASIN|exec/obidos/ASIN)/([A-Z0-9]{10})(?:[/?]|$)", re.I
)


def _amazon(parts: SplitResult) -> str | None:
    m = _AMAZON_ASIN.search(parts.path)
    if not m:
        return None
    return f"https://{parts.hostname}/dp/{m.group(1).upper()}"


_DOUYIN_SHARE = re.compile(r"^/share/(video|note|slides)/(\d+)")


def _douyin_share(parts: SplitResult) -> str | None:
    m = _DOUYIN_SHARE.match(parts.path)
    if not m:
        return None
    kind = "video" if m.group(1) == "video" else "note"
    return f"https://www.douyin.com/{kind}/{m.group(2)}"


_XIAOHEIHE_LINK_ID = re.compile(r"^[0-9a-z]+$", re.I)


def _xiaoheihe_share(parts: SplitResult) -> str | None:
    """App 分享的 api.xiaoheihe.cn/.../web/share?link_id=X 会 302 到帖子页，这里直接改写，不发请求。"""
    params = {k.lower(): v for k, v in parse_qsl(parts.query)}
    link_id = params.get("link_id", "")
    if not _XIAOHEIHE_LINK_ID.match(link_id):
        return None
    return f"https://www.xiaoheihe.cn/app/bbs/link/{link_id}"


_BILIBILI_APP_VIDEO = re.compile(r"^bilibili://video/(\d+)")


def _bilibili_app_download(parts: SplitResult) -> str | None:
    """b23 短链有时跳到 d.bilibili.com 的"下载 App"页，真实地址藏在 schema 或 preUrl 里。"""
    params = {k.lower(): v for k, v in parse_qsl(parts.query)}
    m = _BILIBILI_APP_VIDEO.match(params.get("schema", ""))
    if m:
        return f"https://www.bilibili.com/video/av{m.group(1)}"
    pre = params.get("preurl", "")
    if re.match(r"^https?://", pre, re.I):
        return pre
    return None


_NETEASE_PAGES = r"(?:m/)?(?:song|playlist|album|artist|mv|djradio|dj|program|video)"
_NETEASE_HASH_ROUTE = re.compile(rf"^(/{_NETEASE_PAGES}/?)\?(.*)$")


def _netease_hash_route(parts: SplitResult) -> str | None:
    """网页版的 music.163.com/#/song?id=X&userid=Y：参数在 # 后面，只保留 id。"""
    m = _NETEASE_HASH_ROUTE.match(parts.fragment)
    if not m:
        return None
    ids = [(k, v) for k, v in parse_qsl(m.group(2)) if k.lower() == "id"]
    fragment = m.group(1) + (f"?id={ids[0][1]}" if ids else "")
    if fragment == parts.fragment:
        return None
    return urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, fragment))


AMAZON_DOMAINS = (
    "amazon.com", "amazon.co.uk", "amazon.de", "amazon.fr", "amazon.it", "amazon.es",
    "amazon.co.jp", "amazon.ca", "amazon.com.au", "amazon.in", "amazon.cn",
    "amazon.com.mx", "amazon.com.br", "amazon.nl", "amazon.se", "amazon.pl",
    "amazon.sg", "amazon.ae", "amazon.sa", "amazon.com.tr", "amazon.com.be",
    "amazon.eg", "amazon.ie", "amazon.co.za", "amzn.com",
)

SITE_RULES = (
    # ---- 跳转页解包 ----
    SiteRule(("google.com",), path=re.compile(r"^/url$"), unwrap=("q", "url")),
    SiteRule(("l.facebook.com", "lm.facebook.com", "l.messenger.com"), unwrap=("u",)),
    SiteRule(("l.instagram.com",), unwrap=("u",)),
    SiteRule(("youtube.com",), path=re.compile(r"^/redirect$"), unwrap=("q",)),
    SiteRule(("link.zhihu.com", "link.juejin.cn", "link.csdn.net"), unwrap=("target",)),
    SiteRule(("douban.com",), path=re.compile(r"^/link2/?$"), unwrap=("url",)),
    SiteRule(("jianshu.com",), path=re.compile(r"^/go-wild$"), unwrap=("url",)),
    SiteRule(("steamcommunity.com",), path=re.compile(r"^/linkfilter/?$"), unwrap=("url", "u")),
    SiteRule(("t.umblr.com",), unwrap=("z",)),
    SiteRule(("vk.com",), path=re.compile(r"^/away\.php$"), unwrap=("to",)),
    SiteRule(("out.reddit.com",), unwrap=("url",)),
    # ---- 哔哩哔哩 ----
    SiteRule(("d.bilibili.com",), rewrite=_bilibili_app_download),
    # t、start_progress 是播放进度，和 p（分 P）一样属于内容本身
    SiteRule(("bilibili.com",), path=re.compile(r"^/(video|bangumi/play)/"), keep=_set("p", "t", "start_progress")),
    # 以下特殊页面的白名单参考自 tg-antibv-bot
    SiteRule(("mall.bilibili.com",), path=re.compile(r"^/detail\.html$"), keep=_set("itemsId")),
    SiteRule(("m.bilibili.com",), path=re.compile(r"^/topic-detail"), keep=_set("topic_id")),
    SiteRule(("t.bilibili.com",), path=re.compile(r"^/vote/h5/index"), keep=_set("vote_id")),
    SiteRule(
        ("bilibili.com",),
        remove=_set(
            "timestamp", "unique_k", "bbid", "ts", "buvid", "up_id", "plat_id", "mid",
            "seid", "from", "msource", "is_story_h5", "launch_id", "live_from",
            "trackid", "session_id", "visit_id", "broadcast_type", "is_room_feed",
            "jumpfrom", "hotrank", "popular_rank",
        ),
    ),
    # ---- YouTube ----
    SiteRule(
        ("youtube.com", "youtu.be", "youtube-nocookie.com"),
        remove=_set("si", "is", "feature", "pp", "ab_channel", "kw", "source_ve_path",
                    "embeds_referring_euri", "embeds_referring_origin"),
    ),
    # ---- X / Twitter ----
    SiteRule(
        ("twitter.com", "x.com", "fxtwitter.com", "vxtwitter.com", "fixupx.com"),
        remove=_set("s", "t", "ref_src", "ref_url", "src"),
    ),
    # ---- Instagram / Threads / Facebook ----
    # Instagram 没有额外要删的参数（igsh 等在全局表里），列在这里就不走兜底规则；img_index 是第几张图，保留
    SiteRule(("instagram.com",)),
    SiteRule(("threads.net", "threads.com"), remove=_set("xmt", "slof")),
    SiteRule(
        ("facebook.com",),
        remove=_set("mibextid", "rdid", "share_url", "sfnsn", "__cft__[0]", "__tn__",
                    "__xts__[0]", "ref", "eid", "hc_ref", "fref", "refid"),
    ),
    # ---- TikTok ----
    SiteRule(("tiktok.com",), path=re.compile(r"^/@[^/]+/(video|photo)/"), keep=frozenset()),
    SiteRule(
        ("tiktok.com",),
        remove=_set("_r", "_t", "is_from_webapp", "sender_device", "sender_web_id",
                    "is_copy_url", "share_app_id", "share_link_id", "social_sharing",
                    "source", "tt_from", "u_code", "preview_pb", "timestamp", "user_id",
                    "sec_user_id", "share_author_id", "share_item_id"),
    ),
    # ---- 抖音 ----
    SiteRule(("iesdouyin.com",), rewrite=_douyin_share),
    SiteRule(("douyin.com",), path=re.compile(r"^/(video|note)/"), keep=frozenset()),
    SiteRule(
        ("douyin.com", "iesdouyin.com"),
        remove=_set("previous_page", "enter_from", "share_sign", "share_version",
                    "share_token", "ts", "u_code", "did", "iid", "with_sec_did",
                    "titletype", "from_ssr", "from_aid", "timestamp", "app", "region",
                    "mid", "schema_type", "object_id", "share_app_name", "share_iid",
                    "sec_uid", "share_link_id", "social_sharing", "share_item_id",
                    "share_from_user_id", "source", "tt_from"),
    ),
    # ---- 小红书（笔记页必须保留 xsec_token，否则网页端打不开）----
    SiteRule(
        ("xiaohongshu.com",),
        path=re.compile(r"^/(discovery/item|explore)/"),
        keep=_set("xsec_token", "xsec_source"),
    ),
    SiteRule(
        ("xiaohongshu.com",),
        remove=_set("appuid", "apptime", "share_id", "author_share", "exsource",
                    "shareredid", "app_platform", "app_version", "wechatwid",
                    "wechatorigin", "sourceuserid", "ignoreengage"),
    ),
    # ---- 小黑盒 ----
    SiteRule(("api.xiaoheihe.cn",), path=re.compile(r"^/v3/bbs/app/api/web/share/?$"), rewrite=_xiaoheihe_share),
    SiteRule(("xiaoheihe.cn",), path=re.compile(r"^/app/bbs/link/"), keep=frozenset()),
    SiteRule(
        ("xiaoheihe.cn",),
        remove=_set("h_camp", "h_src", "h_session_id", "new_post_share_style", "new_post_share_style_v2",
                    "share_style", "post_share_style", "share_strategy", "share_app_id"),
    ),
    # ---- 微博 / 知乎 ----
    SiteRule(
        ("weibo.com", "weibo.cn"),
        remove=_set("from", "wm", "sourcetype", "jumpfrom", "luicode", "lfid",
                    "featurecode", "launchid"),
    ),
    SiteRule(
        ("zhihu.com",),
        remove=_set("share_code", "hybrid_search_source", "hybrid_search_extra"),
    ),
    # ---- 微信公众号文章 ----
    SiteRule(("mp.weixin.qq.com",), path=re.compile(r"^/s$"), keep=_set("__biz", "mid", "idx", "sn")),
    SiteRule(("mp.weixin.qq.com",), path=re.compile(r"^/s/"), keep=frozenset()),
    # ---- 网易云音乐 ----
    SiteRule(("music.163.com",), path=re.compile(r"^/?$"), rewrite=_netease_hash_route),
    SiteRule(("music.163.com",), path=re.compile(rf"^/{_NETEASE_PAGES}/?$"), keep=_set("id")),
    # ---- 电商 ----
    SiteRule(
        ("item.taobao.com", "detail.tmall.com", "detail.m.tmall.com", "item.m.taobao.com"),
        path=re.compile(r"^/item\.htm$"),
        keep=_set("id", "skuid"),
    ),
    SiteRule(("item.jd.com", "item.m.jd.com", "item.jd.hk", "npcitem.jd.hk"), keep=frozenset()),
    SiteRule(("yangkeduo.com", "pinduoduo.com"), path=re.compile(r"^/goods\d?\.html$"), keep=_set("goods_id")),
    SiteRule(AMAZON_DOMAINS, rewrite=_amazon),
    SiteRule(
        AMAZON_DOMAINS,
        remove=_set("ref", "ref_", "pd_rd_w", "pd_rd_wg", "pd_rd_r", "pd_rd_i", "pf_rd_p",
                    "pf_rd_r", "pf_rd_s", "pf_rd_t", "pf_rd_i", "pf_rd_m", "psc",
                    "content-id", "linkcode", "tag", "linkid", "camp", "creative",
                    "creativeasin", "ascsubtag", "th", "dib", "dib_tag", "sr", "crid",
                    "sprefix", "qid", "_encoding", "social_share"),
    ),
    # ---- 其他 ----
    SiteRule(
        ("open.spotify.com",),
        remove=_set("si", "context", "nd", "dlsi", "pi", "pt", "sp_cid",
                    "_branch_match_id", "_branch_referrer"),
    ),
    SiteRule(
        ("reddit.com",),
        remove=_set("share_id", "rdt", "ref", "ref_source", "ref_campaign",
                    "correlation_id", "post_fullname", "post_index",
                    "_branch_match_id", "_branch_referrer"),
    ),
    SiteRule(
        ("linkedin.com",),
        remove=_set("trackingid", "refid", "trk", "lipi", "licu", "midtoken", "midsig",
                    "eid", "otptoken", "origin", "rcm", "originalsubdomain"),
    ),
    SiteRule(("medium.com",), remove=_set("source")),
)


# ---------------------------------------------------------------------------
# 短链接（需要发请求展开的域名）
# ---------------------------------------------------------------------------

SHORTENER_HOSTS = (
    # 国内
    "b23.tv", "b23.wtf", "bili2233.cn", "v.douyin.com", "xhslink.com", "t.cn", "url.cn",
    "dwz.cn", "m.tb.cn", "e.tb.cn", "s.click.taobao.com", "3.cn", "u.jd.com",
    "v.kuaishou.com", "v.ixigua.com", "163cn.tv", "surl.amap.com", "sourl.cn",
    # 海外
    "t.co", "bit.ly", "j.mp", "tinyurl.com", "goo.gl", "maps.app.goo.gl", "g.co",
    "share.google", "ow.ly", "buff.ly", "is.gd", "v.gd", "rb.gy", "cutt.ly",
    "shorturl.at", "tiny.cc", "s.id", "lnkd.in", "fb.me", "pin.it", "amzn.to",
    "amzn.eu", "amzn.asia", "a.co", "spoti.fi", "spotify.link", "vm.tiktok.com",
    "vt.tiktok.com", "aka.ms",
)

# 不是专门的短链域名，但某些路径是跳转短链
SHORT_PATH_RULES = (
    (("reddit.com",), re.compile(r"^/r/[^/]+/s/[^/]+/?$")),
    (("facebook.com",), re.compile(r"^/share/")),
    (("tiktok.com",), re.compile(r"^/t/[^/]+/?$")),
)
