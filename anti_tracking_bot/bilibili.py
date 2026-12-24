"""哔哩哔哩专用处理：裸 av/BV/cv 号识别、BV → av 转换。

bv2av 算法移植自 tg-antibv-bot（MIT License, Copyright (c) 2020 Outvi V），
算法说明见 bilibili-API-collect 的 bvid_desc 文档。许可证全文见 THIRD_PARTY_NOTICES.md。
"""

import re
from urllib.parse import urlsplit, urlunsplit

_XOR_CODE = 23442827791579
_MASK_CODE = 2251799813685247
_BASE = 58
_ALPHABET = "FcwAPNKTMug3GV5Lj7EJnHpWsx4tb8haYeviqBz6rkCy12mUSDQX9RdoZf"
_BV_CHARS = "1-9A-HJ-NP-Za-km-z"

BVID_RE = re.compile(rf"^BV1[{_BV_CHARS}]{{9}}$")

# 消息里的裸编号：前面不能紧挨 ASCII 字母数字或 URL 符号，避免误匹配单词和链接里的编号。
# 只排除 ASCII：中文里常写成"看这个BV1xx"，前面紧挨汉字也要能识别
_NOT_IN_URL = r"(?<![A-Za-z0-9_/=.&?#%-])"
_QUERY = r"(?:/?\?([A-Za-z0-9_=&%.-]*))?"
# av/cv 号至少 4 位数字：避免把"AV1 编码"、"import cv2"、"CV1号"这类文字当成编号
BARE_ID_RE = re.compile(
    rf"{_NOT_IN_URL}(?:(?P<bv>BV1[{_BV_CHARS}]{{9}})|(?P<av>[aA][vV][0-9]{{4,20}})|(?P<cv>[cC][vV][0-9]{{4,20}}))"
    rf"(?![{_BV_CHARS}\d]){_QUERY}"
)

_VIDEO_PATH_RE = re.compile(rf"^/video/(BV1[{_BV_CHARS}]{{9}})(/?)$")


def bv2av(bvid: str) -> int:
    """BV 号转 av 号，非法 BV 号抛 ValueError。"""
    if not BVID_RE.match(bvid):
        raise ValueError(f"invalid bvid: {bvid!r}")
    chars = list(bvid)
    chars[3], chars[9] = chars[9], chars[3]
    chars[4], chars[7] = chars[7], chars[4]
    value = 0
    for c in chars[3:]:
        value = value * _BASE + _ALPHABET.index(c)
    return (value & _MASK_CODE) ^ _XOR_CODE


def find_bare_ids(text: str) -> list[str]:
    """把文字里的裸 av/BV/cv 号转成链接（链接中的编号不算）。"""
    urls = []
    for m in BARE_ID_RE.finditer(text or ""):
        query = f"?{m.group(4)}" if m.group(4) else ""
        if m.group("bv"):
            urls.append(f"https://www.bilibili.com/video/{m.group('bv')}{query}")
        elif m.group("av"):
            urls.append(f"https://www.bilibili.com/video/av{m.group('av')[2:]}{query}")
        else:
            urls.append(f"https://www.bilibili.com/read/cv{m.group('cv')[2:]}")
    return urls


def canonical_video_url(url: str) -> str:
    """统一 bilibili.com/video/ 链接的写法：BV 号改成 av 号，去掉 p=1（默认就是第 1 P）。其他链接原样返回。"""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    host = (parts.hostname or "").lower()
    if not (host == "bilibili.com" or host.endswith(".bilibili.com")):
        return url
    if not parts.path.startswith("/video/"):
        return url
    path = parts.path
    if m := _VIDEO_PATH_RE.match(path):
        path = f"/video/av{bv2av(m.group(1))}{m.group(2)}"
    query = "&".join(pair for pair in parts.query.split("&") if pair != "p=1")
    return urlunsplit((parts.scheme, parts.netloc, path, query, parts.fragment))
