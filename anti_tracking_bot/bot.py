"""Telegram bot 入口。"""

import asyncio
import contextlib
import hashlib
import logging
import os
import re
from pathlib import Path

import httpx
from dotenv import load_dotenv
from telegram import (
    BotCommand,
    Chat,
    InlineQueryResultArticle,
    InputTextMessageContent,
    LinkPreviewOptions,
    Message,
    MessageEntity,
    Update,
)
from telegram.error import InvalidToken
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    InlineQueryHandler,
    MessageHandler,
    filters,
)

from .bilibili import BARE_ID_RE, find_bare_ids
from .cleaner import normalize_url, set_fallback
from .clearurls import DEFAULT_RULES_URL, ClearURLsStore
from .concurrency import FairUpdateProcessor
from .healthcheck import HEARTBEAT_INTERVAL, write_heartbeat
from .pipeline import LinkResult, process_links
from .resolver import Resolver, is_short_link
from .version import version_string

log = logging.getLogger(__name__)

MAX_LINKS = 10
MAX_MESSAGE_LEN = 4000
CLEARURLS_REFRESH_SECONDS = 24 * 3600
# 下载失败后隔多久再试：新部署没有缓存，等一整天就一直没有兜底规则
CLEARURLS_RETRY_SECONDS = 600
# 展开短链的总时限：消息回复 15 秒；inline 查询要在 Telegram 的应答期限内回答，只给 8 秒
MESSAGE_RESOLVE_TIMEOUT = 15.0
INLINE_RESOLVE_TIMEOUT = 8.0
# 同时处理的更新数。每个用户另有上限：一个人连发慢短链时，只排自己的队，不挡住其他用户
CONCURRENT_UPDATES = 32
CONCURRENT_UPDATES_PER_USER = 3
# python-telegram-bot 轮询任务的名字；升级后改名的话 tests/test_polling_watch.py 会失败
POLLING_TASK_NAME = "Updater:start_polling:polling_task"
# 只向 Telegram 要用得到的更新类型
ALLOWED_UPDATES = [Update.MESSAGE, Update.INLINE_QUERY]
# inline 输入里的链接。可以不写 https://，但这时必须是"域名/路径"的形式，且前面不能紧挨其他链接的一部分
URL_RE = re.compile(
    r"(?:https?://|(?<![A-Za-z0-9_@/.:-])(?:[a-z0-9-]+\.)+[a-z]{2,}(?::[0-9]+)?/)"
    r"[^\s<>\"'，。！？、；：（）【】《》「」『』“”‘’…]+",
    re.I,
)
_NON_ASCII_RE = re.compile(r"[^\x00-\x7f]")
# 纯文本里链接后面紧跟的英文标点（句号、逗号、右括号等）不算链接的一部分
_TRAILING_PUNCT = ".,;:!?'\""
_CLOSING = {")": "(", "]": "[", "}": "{"}
_TRUNCATED = "…（太长，后面的链接没有显示）"
ERROR_TEXT = "⚠️ 处理时出错了，请稍后再试"

HELP_TEXT = (
    "把带追踪参数的链接发给我，我会：\n"
    "1. 展开短链接（b23.tv、v.douyin.com、xhslink.com、t.co、bit.ly、amzn.to 等）\n"
    "2. 去掉 utm_*、spm、share_source、si、fbclid 等追踪参数\n"
    "3. 哔哩哔哩：BV 号统一转成 av 号，消息里的裸 av/BV/cv 号也会转成链接\n\n"
    "用法：\n"
    "• 私聊：直接发送或转发包含链接的消息\n"
    "• 群组：回复某条消息并发送 /clean，或 /clean <链接>\n"
    "• 任意聊天框：输入 @本机器人用户名 <链接>（需开启 inline 模式）"
)

_URL_ENTITIES = [MessageEntity.URL, MessageEntity.TEXT_LINK]
_URL_FILTER = (
    filters.Entity(MessageEntity.URL)
    | filters.Entity(MessageEntity.TEXT_LINK)
    | filters.CaptionEntity(MessageEntity.URL)
    | filters.CaptionEntity(MessageEntity.TEXT_LINK)
)


def _dedupe(urls: list[str]) -> list[str]:
    seen, out = set(), []
    for u in urls:
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def extract_urls(message: Message | None, *, bare_ids: bool = True) -> list[str]:
    """消息里的链接；bare_ids 时再加上裸 av/BV/cv 号。"""
    if message is None:
        return []
    found = []
    for parsed in (message.parse_entities(_URL_ENTITIES), message.parse_caption_entities(_URL_ENTITIES)):
        for entity, text in parsed.items():
            url = entity.url if entity.type == MessageEntity.TEXT_LINK else text
            if url and not url.lower().startswith(("tg://", "mailto:")):
                found.append(url)
    if bare_ids:
        found += find_bare_ids(message.text or message.caption or "")
    return _dedupe(found)


def _trim_url(url: str) -> str:
    """去掉纯文本链接末尾的标点；右括号只在没有配对的左括号时去掉（维基百科的链接常带括号）。"""
    while url:
        last = url[-1]
        if last in _TRAILING_PUNCT:
            url = url[:-1]
        elif last in _CLOSING and url.count(_CLOSING[last]) < url.count(last):
            url = url[:-1]
        else:
            break
    return url


def _cut_attached_text(url: str) -> str:
    """短链后面直接跟着中文（b23.tv/abc看这个）时去掉中文。其他网站的地址里可能真有中文（维基百科），不动。"""
    head = _NON_ASCII_RE.split(url, maxsplit=1)[0]
    return head if head != url and is_short_link(normalize_url(head)) else url


def extract_urls_from_text(text: str) -> list[str]:
    urls = [u for u in (_trim_url(_cut_attached_text(m)) for m in URL_RE.findall(text or "")) if u]
    return _dedupe(urls + find_bare_ids(text))


def _utf16_len(text: str) -> int:
    # Telegram 按 UTF-16 码元计算消息长度
    return len(text.encode("utf-16-le")) // 2


def format_results(results: list[LinkResult], skipped: int = 0) -> str:
    """skipped：超过 MAX_LINKS 没有处理的链接数。"""
    # 放在最后，正文太长被截断时也要保留
    note = f"\n\n（一次最多处理 {MAX_LINKS} 个链接，后面 {skipped} 个没有处理）" if skipped else ""
    return _format_links(results, MAX_MESSAGE_LEN - _utf16_len(note)) + note


def _format_links(results: list[LinkResult], limit: int) -> str:
    lines = []
    for r in results:
        if r.error:
            lines.append(f"⚠️ 短链展开失败（{r.error}），仅清理了参数：")
        lines.append(r.cleaned)
    if not any(r.changed or r.error for r in results):
        lines.append("\n✅ 未发现追踪参数")
    text = "\n".join(lines)
    if _utf16_len(text) <= limit:
        return text
    # 太长时按整行截断，不把链接从中间切断
    kept: list[str] = []
    for line in lines:
        if _utf16_len("\n".join([*kept, line, _TRUNCATED])) > limit:
            break
        kept.append(line)
    if not kept:  # 单个链接就超长，只能硬截
        return text[: limit // 2 - 1] + "…"
    return "\n".join([*kept, _TRUNCATED])


async def _process(urls: list[str], context: ContextTypes.DEFAULT_TYPE,
                   timeout: float = MESSAGE_RESOLVE_TIMEOUT) -> list[LinkResult]:
    return await process_links(urls, context.application.bot_data["resolver"], timeout)


async def _reply(message: Message, urls: list[str], context: ContextTypes.DEFAULT_TYPE,
                 only_if_changed: bool = False) -> None:
    results = await _process(urls[:MAX_LINKS], context)
    if only_if_changed and not any(r.tracking_removed for r in results):
        return
    await message.reply_text(
        format_results(results, skipped=max(len(urls) - MAX_LINKS, 0)),
        link_preview_options=LinkPreviewOptions(is_disabled=len(results) > 1),
        do_quote=True,
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(HELP_TEXT)


async def on_private_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    urls = extract_urls(message)
    if urls:
        await _reply(message, urls, context)


async def on_group_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    # 群里只处理真正的链接：裸编号没有追踪参数，自动回复只会刷屏
    urls = extract_urls(message, bare_ids=False)
    if urls:
        await _reply(message, urls, context, only_if_changed=True)


async def clean_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    urls = extract_urls(message.reply_to_message) or extract_urls(message)
    if not urls:
        await message.reply_text("用法：回复一条带链接的消息发送 /clean，或 /clean <链接>")
        return
    await _reply(message, urls, context)


async def inline_query(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.inline_query
    urls = extract_urls_from_text(query.query)
    if not urls:
        await query.answer([], cache_time=5, is_personal=True)
        return
    results = await _process(urls[:MAX_LINKS], context, INLINE_RESOLVE_TIMEOUT)
    # 展开失败可能只是暂时的，不让 Telegram 缓存太久
    cache_time = 5 if any(r.error for r in results) else 30
    await query.answer(inline_articles(results), cache_time=cache_time, is_personal=True)


def _inline_title(r: LinkResult) -> str:
    if r.error:
        return f"⚠️ 短链展开失败（{r.error}）"
    return "发送清理后的链接" if r.changed else "链接已是干净的"


def inline_articles(results: list[LinkResult]) -> list[InlineQueryResultArticle]:
    """inline 结果。按清理后的链接去重：结果 ID 重复时 Telegram 会拒绝整个回答；
    超过消息长度上限的结果同样会让整个回答被拒绝，所以跳过。"""
    unique: dict[str, LinkResult] = {}
    for r in results:
        if _utf16_len(r.cleaned) <= MAX_MESSAGE_LEN:
            unique.setdefault(r.cleaned, r)
    results = list(unique.values())
    articles = [
        InlineQueryResultArticle(
            id=hashlib.sha1(r.cleaned.encode()).hexdigest(),
            title=_inline_title(r),
            description=r.cleaned,
            input_message_content=InputTextMessageContent(r.cleaned),
        )
        for r in results
    ]
    joined = "\n".join(r.cleaned for r in results)
    if len(results) > 1 and _utf16_len(joined) <= MAX_MESSAGE_LEN:
        articles.insert(0, InlineQueryResultArticle(
            id=hashlib.sha1(joined.encode()).hexdigest(),
            title=f"发送全部 {len(results)} 个链接",
            description=joined.replace("\n", " "),
            input_message_content=InputTextMessageContent(joined),
        ))
    return articles


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    log.error("Unhandled error", exc_info=context.error)
    # 私聊和命令告诉用户出错了；群组自动清理是用户没主动要求的，出错不回复
    if not isinstance(update, Update) or update.effective_message is None:
        return
    message = update.effective_message
    if message.chat.type != Chat.PRIVATE and not (message.text or "").startswith("/"):
        return
    try:
        await message.reply_text(ERROR_TEXT, do_quote=True)
    except Exception:
        log.warning("Cannot send error reply", exc_info=True)


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name, "").strip().lower()
    if not value:
        return default
    return value in ("1", "true", "yes", "on")


class PollingWatch:
    """盯住库的轮询任务。token 被吊销或重置时库会终止轮询，但进程和事件循环照常运行，
    心跳也照常更新：看起来健康，其实再也收不到任何消息。"""

    def __init__(self) -> None:
        self.task: asyncio.Task | None = None

    def failure(self, app: Application) -> str | None:
        """轮询已经异常停止时返回原因；还在运行、还没启动或正在正常退出时返回 None。"""
        if self.task is None:
            # 心跳任务比轮询任务先启动，第一次多半还找不到
            self.task = next((t for t in asyncio.all_tasks() if t.get_name() == POLLING_TASK_NAME), None)
        if self.task is None:
            # all_tasks() 不含已结束的任务：应用已经在运行却找不到，说明它在两次检查之间就停了
            return "polling task is gone" if app.running and app.updater.running else None
        if self.task.done() and not self.task.cancelled() and (error := self.task.exception()):
            return str(error)
        return None


async def _heartbeat_forever(app: Application) -> None:
    """定期更新心跳文件，供 Docker 健康检查判断事件循环是否还在运转；同时检查轮询有没有停掉。"""
    watch = PollingWatch()
    while True:
        if reason := watch.failure(app):
            log.error("Polling for updates stopped (%s): shutting down", reason)
            app.stop_running()
            return  # 不再更新心跳
        try:
            write_heartbeat()
        except OSError as e:
            log.warning("Cannot write heartbeat: %s", e)
        await asyncio.sleep(HEARTBEAT_INTERVAL)


async def _cancel(task: asyncio.Task | None) -> None:
    if task:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def _refresh_clearurls_forever(store: ClearURLsStore) -> None:
    async with httpx.AsyncClient(follow_redirects=True) as client:
        while True:
            ok = False
            try:
                ok = await store.refresh(client)
            except Exception:  # 刷新任务不能因意外错误永久停止
                log.exception("ClearURLs refresh crashed")
            await asyncio.sleep(CLEARURLS_REFRESH_SECONDS if ok else CLEARURLS_RETRY_SECONDS)


def build_application(token: str, api_url: str | None = None) -> Application:
    """api_url：可选的 Bot API 地址（如自建的 Bot API 服务器、CI 里的模拟服务器），形如 http://host:8081/bot。"""
    resolve_all = _env_bool("RESOLVE_ALL")
    group_auto = _env_bool("GROUP_AUTO_CLEAN")
    use_clearurls = _env_bool("CLEARURLS", default=True)

    async def post_init(app: Application) -> None:
        app.bot_data["resolver"] = Resolver(resolve_all=resolve_all)
        if use_clearurls:
            store = ClearURLsStore(
                Path(os.environ.get("CLEARURLS_CACHE", ".cache/clearurls.json")),
                os.environ.get("CLEARURLS_URL", DEFAULT_RULES_URL),
            )
            store.load_cache()
            set_fallback(store.apply)
            app.bot_data["clearurls_task"] = asyncio.create_task(_refresh_clearurls_forever(store))
        await app.bot.set_my_commands([
            BotCommand("clean", "清理链接（可回复消息使用）"),
            BotCommand("help", "使用说明"),
        ])
        app.bot_data["heartbeat_task"] = asyncio.create_task(_heartbeat_forever(app))
        # CI 冒烟测试按这一行判断已启动
        log.info("anti-tracking-bot %s started as @%s", version_string(), app.bot.username)

    async def post_shutdown(app: Application) -> None:
        await _cancel(app.bot_data.get("heartbeat_task"))
        await _cancel(app.bot_data.get("clearurls_task"))
        resolver = app.bot_data.get("resolver")
        if resolver:
            await resolver.aclose()

    builder = (
        Application.builder()
        .token(token)
        .concurrent_updates(FairUpdateProcessor(CONCURRENT_UPDATES, CONCURRENT_UPDATES_PER_USER))
        .post_init(post_init)
        .post_shutdown(post_shutdown)
    )
    if api_url:
        builder = builder.base_url(api_url)
    app = builder.build()
    # 只处理新消息：编辑过的消息不再回复一次（群组自动清理时每次编辑都会刷屏）
    new = filters.UpdateType.MESSAGE
    app.add_handler(CommandHandler(["start", "help"], start, filters=new))
    app.add_handler(CommandHandler("clean", clean_command, filters=new))
    app.add_handler(MessageHandler(
        new & filters.ChatType.PRIVATE
        & (_URL_FILTER | filters.Regex(BARE_ID_RE) | filters.CaptionRegex(BARE_ID_RE)),
        on_private_message,
    ))
    if group_auto:
        app.add_handler(MessageHandler(new & filters.ChatType.GROUPS & _URL_FILTER, on_group_message))
    app.add_handler(InlineQueryHandler(inline_query))
    app.add_error_handler(on_error)
    return app


class RedactingFormatter(logging.Formatter):
    """把格式化后的整行日志（含异常堆栈）里的 token 换掉。
    python-telegram-bot 在 DEBUG 级别会打印带 token 的 Bot API 地址。"""

    def __init__(self, fmt: str, secret: str) -> None:
        super().__init__(fmt)
        self._secret = secret

    def format(self, record: logging.LogRecord) -> str:
        return super().format(record).replace(self._secret, "<BOT_TOKEN>")


def configure_logging(level_name: str, token: str) -> None:
    level = logging.getLevelNamesMapping().get(level_name.strip().upper() or "INFO")
    if level is None:
        raise SystemExit(f"LOG_LEVEL 不认识：{level_name!r}，可以用 DEBUG、INFO、WARNING、ERROR")
    logging.basicConfig(level=level)
    for handler in logging.getLogger().handlers:
        handler.setFormatter(RedactingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s", token))
    # httpx 的 INFO 日志会打印请求地址（含 token 或用户的链接）
    logging.getLogger("httpx").setLevel(logging.WARNING)
    # 这两个库的 DEBUG 日志会打印整条消息和跳转地址，也就是用户的链接
    for name in ("telegram", "httpcore"):
        logging.getLogger(name).setLevel(max(level, logging.INFO))


def main() -> None:
    load_dotenv()
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("请在环境变量或 .env 中设置 BOT_TOKEN")
    configure_logging(os.environ.get("LOG_LEVEL", ""), token)
    api_url = os.environ.get("TELEGRAM_API_URL", "").strip() or None
    log.info("anti-tracking-bot %s starting", version_string())
    try:
        build_application(token, api_url).run_polling(allowed_updates=ALLOWED_UPDATES)
    except InvalidToken:
        # 启动时 token 不对，或运行中被吊销 / 重置（PollingWatch 发现后停止）：以非 0 退出，日志里能看到原因。
        # 不打印异常内容：启动时的异常文字里有完整 token
        raise SystemExit("Telegram 拒绝了 BOT_TOKEN：token 是否填错、被撤销或重置了？") from None


if __name__ == "__main__":
    main()
