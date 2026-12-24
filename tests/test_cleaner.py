import pytest

from anti_tracking_bot.cleaner import clean_url


@pytest.mark.parametrize(
    "raw, expected",
    [
        # 通用参数
        ("https://example.com/a?utm_source=x&utm_medium=y&id=1", "https://example.com/a?id=1"),
        ("https://example.com/?fbclid=abc", "https://example.com/"),
        ("https://example.com/a?id=1&gclid=z#sec", "https://example.com/a?id=1#sec"),
        ("https://example.com/a#utm_source=x", "https://example.com/a"),
        ("example.com/a?spm=1.2.3", "https://example.com/a"),
        # 不误删功能参数
        ("https://github.com/o/r/blob/main/f.py?ref=dev", "https://github.com/o/r/blob/main/f.py?ref=dev"),
        ("https://example.com/s?q=a%20b&page=2", "https://example.com/s?q=a%20b&page=2"),
        ("https://music.163.com/#/song?id=1", "https://music.163.com/#/song?id=1"),
        # 哔哩哔哩
        (
            "https://www.bilibili.com/video/BV1xx411c7mD/?share_source=copy_web&vd_source=abc&p=2&t=30",
            "https://www.bilibili.com/video/BV1xx411c7mD/?p=2&t=30",
        ),
        ("https://space.bilibili.com/123?spm_id_from=333.1&from=search", "https://space.bilibili.com/123"),
        # YouTube / X
        ("https://youtu.be/dQw4w9WgXcQ?si=abcdef&t=42", "https://youtu.be/dQw4w9WgXcQ?t=42"),
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&pp=ygU&feature=share", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
        ("https://x.com/user/status/123?s=46&t=AbCdEf", "https://x.com/user/status/123"),
        ("https://youtu.be/dQw4w9WgXcQ?is=abcdef", "https://youtu.be/dQw4w9WgXcQ"),
        # Instagram 的 img_index 是第几张图，保留；Threads
        ("https://www.instagram.com/p/x/?img_index=3&igsh=a", "https://www.instagram.com/p/x/?img_index=3"),
        ("https://www.threads.com/@a/post/1?xmt=AQ&slof=1", "https://www.threads.com/@a/post/1"),
        # 抖音 / TikTok
        (
            "https://www.iesdouyin.com/share/video/7300000000000000000/?region=CN&mid=1&u_code=x",
            "https://www.douyin.com/video/7300000000000000000",
        ),
        (
            "https://www.tiktok.com/@user/video/123?is_from_webapp=1&sender_device=pc",
            "https://www.tiktok.com/@user/video/123",
        ),
        # 小红书保留 xsec_token
        (
            "https://www.xiaohongshu.com/discovery/item/abc?app_platform=ios&xsec_token=TOK&xsec_source=app_share&share_id=1",
            "https://www.xiaohongshu.com/discovery/item/abc?xsec_token=TOK&xsec_source=app_share",
        ),
        # 小黑盒：分享链接改写成帖子页，帖子页去掉全部参数，其他页面只删追踪参数
        (
            "https://api.xiaoheihe.cn/v3/bbs/app/api/web/share?h_camp=link&h_session_id=abc&h_src=YXBwX3NoYXJl"
            "&link_id=9b8372ceeb45&new_post_share_style_v2=1",
            "https://www.xiaoheihe.cn/app/bbs/link/9b8372ceeb45",
        ),
        (
            "https://api.xiaoheihe.cn/v3/bbs/app/api/web/share?link_id=103973664",
            "https://www.xiaoheihe.cn/app/bbs/link/103973664",
        ),
        (
            "https://www.xiaoheihe.cn/app/bbs/link/57b172affdbc?h_camp=link&h_src=YXBwX3NoYXJl&share_channel=3",
            "https://www.xiaoheihe.cn/app/bbs/link/57b172affdbc",
        ),
        (
            "https://api.xiaoheihe.cn/game/share_game_detail?appid=730&game_type=pc&h_src=YXBwX3NoYXJl&share_app_id=1",
            "https://api.xiaoheihe.cn/game/share_game_detail?appid=730&game_type=pc",
        ),
        # link_id 不合法时不改写，只删追踪参数
        (
            "https://api.xiaoheihe.cn/v3/bbs/app/api/web/share?link_id=a/b&h_src=x",
            "https://api.xiaoheihe.cn/v3/bbs/app/api/web/share?link_id=a/b",
        ),
        # 电商
        (
            "https://item.taobao.com/item.htm?id=123&spm=a&ali_trackid=x&sku_properties=1",
            "https://item.taobao.com/item.htm?id=123",
        ),
        ("https://item.jd.com/100012043978.html?cu=true&utm_term=x", "https://item.jd.com/100012043978.html"),
        (
            "https://www.amazon.com/Some-Product-Name/dp/B08N5WRWNW/ref=sr_1_1?crid=X&keywords=y",
            "https://www.amazon.com/dp/B08N5WRWNW",
        ),
        ("https://www.amazon.eg/x/dp/B08N5WRWNW?tag=y", "https://www.amazon.eg/dp/B08N5WRWNW"),
        ("https://amzn.com/dp/B08N5WRWNW?tag=y", "https://amzn.com/dp/B08N5WRWNW"),
        # 微信
        (
            "https://mp.weixin.qq.com/s?__biz=MzA&mid=1&idx=1&sn=abc&chksm=zz&scene=21",
            "https://mp.weixin.qq.com/s?__biz=MzA&mid=1&idx=1&sn=abc",
        ),
        # 跳转页解包
        (
            "https://www.google.com/url?q=https://example.com/p%3Futm_source%3Dg%26a%3D1&sa=D",
            "https://example.com/p?a=1",
        ),
        ("https://link.zhihu.com/?target=https%3A//example.com/x", "https://example.com/x"),
        # 非 http 原样返回
        ("tg://resolve?domain=x", "tg://resolve?domain=x"),
    ],
)
def test_clean_url(raw, expected):
    assert clean_url(raw) == expected


def test_idempotent():
    url = "https://www.bilibili.com/video/BV1xx411c7mD/?p=2"
    assert clean_url(clean_url(url)) == url


def test_idempotent_xiaoheihe():
    once = clean_url("https://api.xiaoheihe.cn/v3/bbs/app/api/web/share?h_src=YXBwX3NoYXJl&link_id=57b172affdbc")
    assert clean_url(once) == once


@pytest.mark.parametrize(
    "raw, expected",
    [
        # 片段开头的 ? 保留
        ("https://example.com/a#?a=1&utm_source=x", "https://example.com/a#?a=1"),
        ("https://example.com/a#?utm_source=x", "https://example.com/a"),
        # 网易云网页版的 #/ 路由：只保留 id
        ("https://music.163.com/#/song?id=1&userid=2", "https://music.163.com/#/song?id=1"),
        ("https://music.163.com/#/playlist?userid=2&id=9", "https://music.163.com/#/playlist?id=9"),
        ("https://music.163.com/song?id=1&userid=2", "https://music.163.com/song?id=1"),
        ("https://music.163.com/#/djradio?id=1&userid=2", "https://music.163.com/#/djradio?id=1"),
        # B 站播放进度保留
        (
            "https://www.bilibili.com/video/BV1xx411c7mD/?start_progress=1000&share_source=x",
            "https://www.bilibili.com/video/BV1xx411c7mD/?start_progress=1000",
        ),
    ],
)
def test_clean_url_fragments_and_progress(raw, expected):
    assert clean_url(raw) == expected
