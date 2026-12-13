"""
title: 制造业 ChatBI
version: 0.1.0
description: 将当前用户的对话转发给独立 ChatBI 服务。
"""

import json
import os
import uuid

import httpx
from pydantic import BaseModel


class Pipe:
    class Valves(BaseModel):
        backend_url: str = os.getenv("CHATBI_BACKEND", "")

    def __init__(self):
        self.valves = self.Valves()
        self.name = "制造业 ChatBI"

    async def pipe(
        self,
        body: dict,
        __user__: dict,
        __chat_id__=None,
        __message_id__=None,
        __metadata__=None,
        __event_emitter__=None,
        __task__=None,
    ):
        if __task__:
            # Portal title / tags / follow-up jobs must never re-run business requests.
            yield "制造业 ChatBI" if "title" in str(__task__) else ""
            return
        meta = __metadata__ or {}
        chat = __chat_id__ or meta.get("chat_id")
        secret = os.getenv("CHATBI_SECRET")
        if (
            not secret
            or not self.valves.backend_url
            or not chat
            or not __user__.get("id")
        ):
            yield "缺少 ChatBI 服务配置或会话身份。"
            return
        messages = []
        for m in body["messages"]:
            if m["role"] not in ("user", "assistant"):
                continue
            content = m.get("content", "")
            if isinstance(content, list):
                content = "\n".join(
                    c["text"] for c in content if c.get("type") == "text"
                )
            if content:
                messages.append({"role": m["role"], "content": content})
        payload = {
            "chat_id": chat,
            "message_id": __message_id__ or meta.get("message_id") or uuid.uuid4().hex,
            "user": {k: __user__.get(k) for k in ("id", "role")},
            "messages": messages[-40:],
        }

        async def emit(event, data):
            if __event_emitter__:
                await __event_emitter__({"type": event, "data": data})

        finished = False
        try:
            async with (
                httpx.AsyncClient(timeout=45, trust_env=False) as client,
                client.stream(
                    "POST",
                    self.valves.backend_url.rstrip("/") + "/api/v1/chat/stream",
                    json=payload,
                    headers={"Authorization": "Bearer " + secret},
                ) as response,
            ):
                response.raise_for_status()
                event = ""
                async for line in response.aiter_lines():
                    if line.startswith("event:"):
                        event = line[6:].strip()
                    if not line.startswith("data:"):
                        continue
                    data = json.loads(line[5:])
                    if event == "delta":
                        yield data["text"]
                    elif event == "status":
                        await emit(
                            "status",
                            {"description": data["description"], "done": False},
                        )
                    elif event in ("chart", "artifact"):
                        url = data["url"]
                        if event == "chart":
                            await emit("embeds", {"embeds": [url]})
                        tag = "!" if data["kind"] in ("gif", "png") else ""
                        yield f"\n\n{tag}[{data['title']}]({url})"
                    elif event == "error":
                        yield data["message"] + f"\n\n请求编号 {data['request_id']}"
                    elif event == "done":
                        finished = True
                        break
                if not finished:
                    yield "\n\n连接中断，当前结果可能不完整。"
        except (httpx.HTTPError, ValueError, KeyError):
            yield "\n\nChatBI 服务连接失败或响应不完整，请稍后重试。"
        finally:
            await emit(
                "status",
                {"description": "处理结束" if finished else "连接结束", "done": True},
            )
