"""并发限制：先限制每个用户，再限制总数。"""

import asyncio
import contextlib
from collections.abc import AsyncIterator, Awaitable
from typing import Any

from telegram import Update
from telegram.ext import BaseUpdateProcessor

# 库自己的上限在进入 do_process_update 之前就占位：设得足够大，让排队只发生在下面的两层限制里，
# 否则一个人连发消息时，还在等自己名额的更新也会占满它
_LIBRARY_LIMIT = 10_000


class FairUpdateProcessor(BaseUpdateProcessor):
    """每个用户同时最多处理 per_user 条更新，多出的排队，排队时不占总名额 total。"""

    def __init__(self, total: int, per_user: int) -> None:
        super().__init__(_LIBRARY_LIMIT)
        self.total = total
        self.per_user = per_user
        self._total = asyncio.Semaphore(total)
        # 用户 ID → (信号量, 正在用和等待的更新数)；用完就删，不会越积越多
        self._users: dict[int, tuple[asyncio.Semaphore, int]] = {}

    @contextlib.asynccontextmanager
    async def _user_slot(self, key: int | None) -> AsyncIterator[None]:
        if key is None:
            yield
            return
        semaphore, count = self._users.get(key, (asyncio.Semaphore(self.per_user), 0))
        self._users[key] = (semaphore, count + 1)
        try:
            async with semaphore:
                yield
        finally:
            count = self._users[key][1] - 1
            if count:
                self._users[key] = (semaphore, count)
            else:
                del self._users[key]

    async def do_process_update(self, update: object, coroutine: Awaitable[Any]) -> None:
        async with self._user_slot(_sender_id(update)), self._total:
            await coroutine

    async def initialize(self) -> None:
        pass

    async def shutdown(self) -> None:
        pass


def _sender_id(update: object) -> int | None:
    if not isinstance(update, Update):
        return None
    # 匿名管理员、以频道身份发言的人共用同一个占位用户，按 sender_chat 区分
    sender = update.effective_sender
    return sender.id if sender else None
