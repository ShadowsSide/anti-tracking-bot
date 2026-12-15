"""CI 冒烟测试用的模拟 Telegram Bot API 服务器（只用标准库）。

bot 设置 TELEGRAM_API_URL=http://<host>:8081/bot 后连到这里，不需要真实 token 和外网：
getMe 返回一个假 bot；getUpdates 第一次返回一条私聊消息（带追踪参数的链接，冒烟测试检查 bot 的回复），
之后等一会儿返回空列表（模拟长轮询）；sendMessage 返回一条消息，其他方法一律返回成功。
每个请求打印一行方法名，sendMessage 另外打印回复的文字（假链接），方便在日志里检查；不打印 token。
"""

import json
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

PORT = int(os.environ.get("MOCK_BOT_API_PORT", "8081"))
POLL_DELAY = 1.0
_PATH_RE = re.compile(r"^/bot[^/]+/(\w+)$")

BOT_USER = {
    "id": 1000000001,
    "is_bot": True,
    "first_name": "CI",
    "username": "ci_anti_tracking_bot",
    "can_join_groups": True,
    "can_read_all_group_messages": False,
    "supports_inline_queries": True,
}

# 冒烟测试发给 bot 的消息；bot 应回复 SMOKE_EXPECTED（CI 在 telegram 服务的日志里查找）
SMOKE_TEXT = "https://example.com/?utm_source=ci&id=1"
SMOKE_EXPECTED = "https://example.com/?id=1"
SMOKE_CHAT = {"id": 42, "type": "private", "first_name": "CI"}
SMOKE_UPDATE = {
    "update_id": 1,
    "message": {
        "message_id": 1,
        "date": 0,
        "chat": SMOKE_CHAT,
        "from": {"id": 42, "is_bot": False, "first_name": "CI"},
        "text": SMOKE_TEXT,
        "entities": [{"type": "url", "offset": 0, "length": len(SMOKE_TEXT)}],
    },
}
_delivered = threading.Event()
_lock = threading.Lock()


def _params(handler: BaseHTTPRequestHandler, body: bytes) -> dict:
    ctype = handler.headers.get("Content-Type", "")
    if "json" in ctype:
        return json.loads(body or b"{}")
    return {k: v[0] for k, v in parse_qs(body.decode()).items()}


class Handler(BaseHTTPRequestHandler):
    def _respond(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        m = _PATH_RE.match(self.path.split("?", 1)[0])
        if not m:
            self._send(404, {"ok": False, "error_code": 404, "description": "Not Found"})
            return
        method = m.group(1)
        print(f"mock-bot-api: {method}", flush=True)
        if method == "getMe":
            result = BOT_USER
        elif method == "getUpdates":
            with _lock:
                first = not _delivered.is_set()
                _delivered.set()
            if first:
                result = [SMOKE_UPDATE]
            else:
                time.sleep(POLL_DELAY)
                result = []
        elif method == "sendMessage":
            text = _params(self, body).get("text", "")
            print(f"mock-bot-api: sendMessage text={text!r}", flush=True)
            result = {"message_id": 2, "date": int(time.time()), "chat": SMOKE_CHAT, "text": text}
        else:
            result = True
        self._send(200, {"ok": True, "result": result})

    do_GET = _respond
    do_POST = _respond

    def _send(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args) -> None:  # 默认的访问日志会带上含 token 的路径
        pass


def main() -> None:
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"mock-bot-api: listening on :{PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
