"""KinEcho 家庭留言服务端（FastAPI + SQLite）。

一句话说明：设备录音上传到这里，手机打开这个网页就能听、能回话；
手机说的话存在这里，设备长轮询取走并播放。

启动：
    uvicorn app:app --host 0.0.0.0 --port 8000
环境变量：
    KINECHO_DATA_DIR     数据目录（默认 ./data）
    KINECHO_TOKEN        共享访问口令（默认 dev-token，局域网先跑通）
    KINECHO_WEB_TOKEN    手机网页用的口令（默认同 KINECHO_TOKEN）
    KINECHO_DEVICE_TOKEN 设备用的口令（默认同 KINECHO_TOKEN）
    KINECHO_DEVICE_ID    默认设备名（默认 kinecho）
"""

from __future__ import annotations

import asyncio
import hmac
import os
import re
import time
from pathlib import Path
from typing import Annotated, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from store import (
    DIRECTION_DOWN,
    DIRECTION_UP,
    MAX_AUDIO_BYTES,
    Store,
    WavError,
    now_ms,
)

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("KINECHO_DATA_DIR", BASE_DIR / "data"))
DEFAULT_DEVICE = os.environ.get("KINECHO_DEVICE_ID", "kinecho")
SHARED_TOKEN = os.environ.get("KINECHO_TOKEN", "dev-token")
WEB_TOKEN = os.environ.get("KINECHO_WEB_TOKEN", SHARED_TOKEN)
DEVICE_TOKEN = os.environ.get("KINECHO_DEVICE_TOKEN", SHARED_TOKEN)
MAX_POLL_SECONDS = 30

store = Store(DATA_DIR)

app = FastAPI(title="KinEcho", version="0.1.0", docs_url="/api/docs", openapi_url="/api/openapi.json")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")


# --------------------------------------------------------------------- 鉴权

def _extract_token(authorization: Optional[str], x_token: Optional[str], query_token: Optional[str]) -> str:
    if x_token:
        return x_token
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return query_token or ""


def _match(token: str, candidates: tuple[str, ...]) -> bool:
    return any(hmac.compare_digest(token, c) for c in candidates if c)


def require_token(
    authorization: Annotated[Optional[str], Header()] = None,
    x_kinecho_token: Annotated[Optional[str], Header()] = None,
    token: Optional[str] = Query(None),
) -> str:
    """设备与网页共用一个口令，只是候选集合不同（方便以后给设备单独发 token）。"""
    plain = _extract_token(authorization, x_kinecho_token, token)
    if not plain:
        raise HTTPException(status_code=401, detail="缺少口令")
    if not _match(plain, (DEVICE_TOKEN, WEB_TOKEN)):
        raise HTTPException(status_code=401, detail="口令不对")
    return plain


Auth = Annotated[str, Depends(require_token)]


def _device_or_default(device: Optional[str]) -> str:
    name = (device or DEFAULT_DEVICE).strip() or DEFAULT_DEVICE
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name):
        raise HTTPException(status_code=400, detail="device 只允许字母/数字/下划线/短横线")
    return name


# --------------------------------------------------------------------- 页面

@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(BASE_DIR / "static" / "index.html", media_type="text/html")


@app.get("/api/v1/health", include_in_schema=False)
async def health() -> dict:
    return {"ok": True, "service": "kinecho", "time": now_ms()}


# --------------------------------------------------------------------- 消息

@app.post("/api/v1/messages")
async def create_message(
    request: Request,
    _: Auth,
    direction: str = Query(..., pattern="^(up|down)$"),
    device: Optional[str] = Query(None),
    duration_hint_ms: Optional[int] = Query(None, alias="duration"),
) -> JSONResponse:
    """上传一条 WAV 留言。

    ``direction=up``   设备（孩子）说的话
    ``direction=down`` 网页（父母）说的话，会被设备长轮询取走
    """
    dev = _device_or_default(device)
    declared = request.headers.get("content-length")
    if declared and int(declared) > MAX_AUDIO_BYTES:
        raise HTTPException(status_code=413, detail=f"录音太大（上限 {MAX_AUDIO_BYTES // 1024} KB）")
    body = await request.body()
    if not body:
        raise HTTPException(status_code=400, detail="空请求体，应直接 POST WAV 文件内容")

    try:
        msg = await run_in_threadpool(
            store.create_message, device=dev, direction=direction, audio=body
        )
    except WavError as exc:
        raise HTTPException(status_code=415, detail=f"不是合法 WAV：{exc}") from exc

    if direction == DIRECTION_DOWN:
        # 下行消息立刻唤醒正在长轮询的设备（这里靠轮询循环读库，见 inbox）
        store.touch_device(dev)
    return JSONResponse({"ok": True, "message": msg}, status_code=201)


@app.get("/api/v1/messages")
async def list_messages(
    _: Auth,
    device: Optional[str] = Query(None),
    direction: Optional[str] = Query(None, pattern="^(up|down)$"),
    after: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    unplayed_only: bool = Query(False),
) -> dict:
    rows = await run_in_threadpool(
        store.list_messages,
        _device_or_default(device) if device else None,
        direction,
        after,
        limit,
        unplayed_only,
    )
    return {"messages": rows, "server_time": now_ms()}


@app.get("/api/v1/messages/{msg_id}/audio")
async def get_audio(msg_id: int, _: Auth) -> FileResponse:
    msg = store.get_message(msg_id)
    path = store.audio_path(msg_id)
    if not msg or path is None:
        raise HTTPException(status_code=404, detail="消息不存在")
    if not path.exists():
        raise HTTPException(status_code=410, detail="音频文件已被清理")
    return FileResponse(
        path,
        media_type=msg["mime"],
        headers={"Cache-Control": "private, max-age=86400"},
    )


@app.post("/api/v1/messages/{msg_id}/played")
async def mark_played(msg_id: int, _: Auth) -> dict:
    msg = await run_in_threadpool(store.mark_played, msg_id)
    if not msg:
        raise HTTPException(status_code=404, detail="消息不存在")
    return {"ok": True, "message": msg}


@app.delete("/api/v1/messages/{msg_id}")
async def delete_message(msg_id: int, _: Auth) -> dict:
    ok = await run_in_threadpool(store.delete_message, msg_id)
    if not ok:
        raise HTTPException(status_code=404, detail="消息不存在")
    return {"ok": True, "id": msg_id}


@app.delete("/api/v1/messages")
async def purge_messages(_: Auth, device: Optional[str] = Query(None)) -> dict:
    """一键清除某设备的全部留言（文件同时删除，不可恢复）。"""
    n = await run_in_threadpool(store.purge_device, _device_or_default(device))
    return {"ok": True, "deleted": n}


# --------------------------------------------------------------- 设备接口

@app.get("/api/v1/device/{device}/inbox")
async def device_inbox(
    device: str,
    _: Auth,
    after: int = Query(0, ge=0),
    wait: int = Query(0, ge=0, le=MAX_POLL_SECONDS),
) -> dict:
    """设备拉取待播放留言（长轮询）。

    没有新消息时最多挂 ``wait`` 秒再返回空列表；设备拿到后按 ``id`` 升序播放，
    每播完一条 POST /api/v1/messages/{id}/played。
    """
    dev = _device_or_default(device)
    deadline = time.monotonic() + wait
    store.touch_device(dev, poll=True)

    while True:
        rows = await run_in_threadpool(store.inbox, dev, after)
        remaining = deadline - time.monotonic()
        if rows or remaining <= 0:
            cursor = max([r["id"] for r in rows], default=after)
            return {
                "ok": True,
                "messages": rows,
                "cursor": cursor,
                "wait_ms": int(max(0.0, wait - max(0.0, remaining)) * 1000),
                "server_time": now_ms(),
            }
        await asyncio.sleep(min(0.25, remaining))


@app.post("/api/v1/device/{device}/heartbeat")
async def device_heartbeat(device: str, _: Auth, body: Optional[dict] = None) -> dict:
    dev = _device_or_default(device)
    store.touch_device(dev)
    return {"ok": True, "status": store.device_status(dev), "body": body or {}}


@app.get("/api/v1/status")
async def status(_: Auth, device: Optional[str] = Query(None)) -> dict:
    return {"ok": True, "devices": [store.device_status(_device_or_default(device))]}


# ------------------------------------------------------------------ 调试

@app.exception_handler(WavError)
async def _wav_error_handler(_req: Request, exc: WavError) -> JSONResponse:
    return JSONResponse({"ok": False, "error": str(exc)}, status_code=415)


if __name__ == "__main__":  # pragma: no cover - 手动起服务用
    import uvicorn

    uvicorn.run(
        app,
        host=os.environ.get("KINECHO_HOST", "0.0.0.0"),
        port=int(os.environ.get("KINECHO_PORT", "8000")),
    )
