"""长连接收消息的子进程：飞书（lark-oapi WebSocket 长连接）、钉钉（dingtalk-stream Stream 模式）。
放在子进程里：两个 SDK 各自管理 asyncio 事件循环（lark-oapi 在模块导入时就绑定了全局 loop），和工作室的事件循环隔离。

用法：python -m cyber_worker.infra.notify.inbound feishu|dingtalk
凭据从环境变量 CW_NOTIFY_ID / CW_NOTIFY_SECRET 读（不进命令行）。
stdout 每行一个 JSON：{"text": …, "target": 会话 id} 或 {"state": "connected" | "error", "error": …}。
"""
from __future__ import annotations

import json
import os
import sys


def _say(**kw) -> None:
    print(json.dumps(kw, ensure_ascii=False), flush=True)


def feishu(app_id: str, secret: str) -> None:
    import lark_oapi as lark

    def on_message(data) -> None:
        msg = data.event.message
        if msg.message_type != "text":
            return
        try:
            text = json.loads(msg.content).get("text", "")
        except ValueError:
            return
        _say(text=text, target=msg.chat_id)

    handler = lark.EventDispatcherHandler.builder("", "").register_p2_im_message_receive_v1(on_message).build()
    client = lark.ws.Client(app_id, secret, event_handler=handler, log_level=lark.LogLevel.ERROR)
    _say(state="connected")
    client.start()


def dingtalk(client_id: str, secret: str) -> None:
    import dingtalk_stream

    class Handler(dingtalk_stream.ChatbotHandler):
        async def process(self, callback):
            msg = dingtalk_stream.ChatbotMessage.from_dict(callback.data)
            text = (msg.text.content if msg.text else "") or ""
            _say(text=text.strip(), target=msg.sender_staff_id or "")
            return dingtalk_stream.AckMessage.STATUS_OK, "OK"

    client = dingtalk_stream.DingTalkStreamClient(dingtalk_stream.Credential(client_id, secret))
    client.register_callback_handler(dingtalk_stream.ChatbotMessage.TOPIC, Handler())
    _say(state="connected")
    client.start_forever()


def plain_error(kind: str, err: Exception) -> str:
    """SDK 的异常 → 给用户看的一句话。"""
    name = {"feishu": "飞书", "dingtalk": "钉钉"}.get(kind, "平台")
    text = str(err).lower()
    if any(w in text for w in ("app_id", "appkey", "invalid", "secret", "auth", "401", "403")):
        return f"{name}不认这组凭据：检查两项是不是复制全了，应用有没有发布"
    return f"{name}的长连接断了，会自动重连"


def main() -> int:
    kind = sys.argv[1] if len(sys.argv) > 1 else ""
    ident, secret = os.environ.get("CW_NOTIFY_ID", ""), os.environ.get("CW_NOTIFY_SECRET", "")
    try:
        {"feishu": feishu, "dingtalk": dingtalk}[kind](ident, secret)
    except KeyError:
        _say(state="error", error=f"不认识的平台：{kind}")
        return 2
    except Exception as e:  # noqa: BLE001 —— 告诉父进程，由它决定重启
        _say(state="error", error=plain_error(kind, e))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
