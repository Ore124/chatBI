import asyncio
import json
import logging
import uuid

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field, ValidationError

from ..agent.runner import run
from ..core.config import BASE, Problem
from ..security.access import check_pipe, owner

router = APIRouter()


class User(BaseModel):
    id: str = Field(min_length=1, max_length=200)
    role: str


class Message(BaseModel):
    role: str
    content: str = Field(max_length=100000)


class RequestBody(BaseModel):
    chat_id: str = Field(min_length=1, max_length=200)
    message_id: str = Field(min_length=1, max_length=200)
    user: User
    messages: list[Message] = Field(min_length=1, max_length=200)


@router.get("/health/live")
async def live():
    return {"status": "ok"}


@router.get("/health/ready")
async def ready(request: Request):
    app = request.app.state
    with app.store.tx() as db:
        db.execute("SELECT 1 FROM chats LIMIT 1")
    if not (BASE / "app/static/plotly-3.1.0.min.js").is_file():
        raise HTTPException(503)
    return {
        "status": "ready",
        "data": app.cfg.data_mode,
        "model": app.cfg.model_id
        if app.cfg.deepseek_api_key and app.cfg.planner != "offline"
        else "offline",
    }


@router.get("/api/v1/artifacts/{id}")
async def artifact(id: str, chat_id: str, request: Request):
    app = request.app.state
    uid = await owner(request, app.cfg)
    try:
        path = app.store.path((uid, chat_id), id)
    except Problem:
        raise HTTPException(404, "资源不存在") from None
    return FileResponse(
        path,
        filename=path.name,
        content_disposition_type="attachment" if path.suffix == ".xlsx" else "inline",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        },
    )


@router.post("/api/v1/chat/stream")
async def stream(body: RequestBody, request: Request):
    app = request.app.state
    check_pipe(app.cfg, request.headers.get("authorization", ""))
    request_id = uuid.uuid4().hex

    async def events():
        queue = asyncio.Queue()

        async def emit(kind, data):
            await queue.put((kind, data))

        async def produce():
            status = "error"
            try:
                async with asyncio.timeout(300):
                    status = await run(app, body, request_id, emit)
            except Exception as exc:  # noqa: BLE001 - SSE has started. Never leak upstream exceptions.
                if isinstance(exc, Problem):
                    status, msg = exc.code, str(exc)
                elif isinstance(exc, (httpx.TimeoutException, TimeoutError)):
                    status, msg = "timeout", "请求超时"
                elif isinstance(exc, httpx.HTTPError):
                    msg = "上游服务不可用，请检查连接或模型配置"
                elif isinstance(exc, (ValueError, ValidationError)):
                    msg = "数据或查询参数不符合约定，请检查字段、时间和数值"
                else:
                    logging.getLogger("chatbi").error(
                        "request=%s exception=%s", request_id, type(exc).__name__
                    )
                    msg = "服务处理失败，请凭请求编号核对审计记录"
                await emit(
                    "error", {"message": ("模拟数据 · " if app.cfg.mock else "") + msg, "code": status}
                )
            finally:
                await emit("done", {"status": status})

        task = asyncio.create_task(produce())
        try:
            while True:
                try:
                    event, data = await asyncio.wait_for(queue.get(), 10)
                except TimeoutError:
                    yield ": heartbeat\n\n"
                    continue
                data["request_id"] = request_id
                yield f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                if event == "done":
                    break
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"},
    )
