"""KinEcho 家庭留言服务端（FastAPI + SQLite）。

一个域名，**两个互不相通的认证面**：

    人（家长网页）  管理员口令 → HttpOnly 会话 cookie（原句只用来换一次 cookie）
    机器（设备）    配对码 claim → per-device token（库里只存 sha256）

这样做而不是共用一个口令，是因为设备令牌必须**可吊销**（服务端删一行即可）：
编进固件的共享口令泄露了只能重编重烧，而且拿到它就等于拿到全部权限。

启动：
    KINECHO_ADMIN_PASSWORD='...' uvicorn app:app --host 0.0.0.0 --port 8000

环境变量：
    KINECHO_ADMIN_PASSWORD    必填，缺了直接启动失败（fail-closed）
    KINECHO_DATA_DIR          数据目录（默认 ./data）
    KINECHO_DEVICE_ID         默认设备名（默认 kinecho）
    KINECHO_COOKIE_SECURE     1=只发 Secure cookie（默认 1，本地 http 调试设 0）
    KINECHO_SESSION_DAYS      会话有效期（默认 7）
    KINECHO_RETENTION_DAYS    留言保留天数，0=不自动清理（默认 7）
    KINECHO_PAIR_TTL          配对码有效期秒数（默认 600）
    KINECHO_SCRYPT_N          口令派生强度（默认 32768，测试可调小）
    KINECHO_DEBUG             1=打开 /api/docs 和 openapi.json
"""

from __future__ import annotations

import asyncio
import os
import re
import threading
import time
from contextlib import asynccontextmanager, contextmanager, nullcontext
from pathlib import Path
from typing import Annotated, Optional
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from auth import (
    COOKIE_NAME,
    AdminPassword,
    RateLimiter,
    hash_token,
    new_pair_code,
    new_token,
    normalize_pair_code,
)
from store import DIRECTION_DOWN, DIRECTION_UP, MAX_AUDIO_BYTES, Store, WavError, now_ms

BASE_DIR = Path(__file__).resolve().parent


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


DATA_DIR = Path(os.environ.get("KINECHO_DATA_DIR", BASE_DIR / "data"))
DEFAULT_DEVICE = os.environ.get("KINECHO_DEVICE_ID", "kinecho")
COOKIE_SECURE = os.environ.get("KINECHO_COOKIE_SECURE", "1") != "0"
SESSION_TTL_MS = _env_int("KINECHO_SESSION_DAYS", 7) * 86_400_000
RETENTION_DAYS = _env_int("KINECHO_RETENTION_DAYS", 7)
PAIR_TTL_MS = _env_int("KINECHO_PAIR_TTL", 600) * 1000
DEBUG = os.environ.get("KINECHO_DEBUG", "") not in ("", "0")
MAX_POLL_SECONDS = 30
MAX_POLLS_PER_DEVICE = 2  # 一台设备最多同时挂几个长轮询，防令牌被偷后开满天

# 限速参数（测试里会调小）
LOGIN_LIMIT = _env_int("KINECHO_LOGIN_LIMIT", 8)
LOGIN_WINDOW_S = _env_int("KINECHO_LOGIN_WINDOW", 300)
CLAIM_IP_LIMIT = _env_int("KINECHO_CLAIM_IP_LIMIT", 3)
CLAIM_GLOBAL_LIMIT = _env_int("KINECHO_CLAIM_GLOBAL_LIMIT", 30)
CLAIM_WINDOW_S = _env_int("KINECHO_CLAIM_WINDOW", 3600)

_ADMIN_PASSWORD = os.environ.get("KINECHO_ADMIN_PASSWORD", "")
if not _ADMIN_PASSWORD:
    raise RuntimeError(
        "缺少 KINECHO_ADMIN_PASSWORD。服务端不会用默认口令启动，"
        "请先设置一个强口令（`python server/genpass.py` 可以生成）。"
    )

ADMIN = AdminPassword(_ADMIN_PASSWORD, n=_env_int("KINECHO_SCRYPT_N", 1 << 15))
_strength_note = AdminPassword.strength_warning(_ADMIN_PASSWORD)
if _strength_note:
    print(f"[KinEcho] 警告：{_strength_note}", flush=True)

store = Store(DATA_DIR)
LOGIN_LIMITER = RateLimiter()
CLAIM_LIMITER = RateLimiter()

# 长轮询并发计数（device -> 正在挂起的请求数）
_POLL_SLOTS: dict[str, int] = {}
_POLL_SLOTS_LOCK = threading.Lock()


# ---------------------------------------------------------------- 后台任务

async def _retention_loop() -> None:
    """按天清理过期留言：孩子的声音不该在服务器上无限期留着。"""
    cutoff_ms = RETENTION_DAYS * 86_400_000
    while True:
        try:
            removed = await run_in_threadpool(store.purge_older_than, now_ms() - cutoff_ms)
            if removed:
                print(f"[KinEcho] 留存策略：清理了 {removed} 条超过 {RETENTION_DAYS} 天的留言",
                      flush=True)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pragma: no cover - 后台任务不应拖垮服务
            print(f"[KinEcho] 留存清理失败：{exc}", flush=True)
        await asyncio.sleep(3600)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    task = asyncio.create_task(_retention_loop()) if RETENTION_DAYS > 0 else None
    try:
        yield
    finally:
        if task:
            task.cancel()


app = FastAPI(
    title="KinEcho",
    version="0.2.0",
    docs_url="/api/docs" if DEBUG else None,
    openapi_url="/api/openapi.json" if DEBUG else None,
    redoc_url=None,
    lifespan=lifespan,
)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")


# ------------------------------------------------------------------ 校验

_DEVICE_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


def _check_device(name: Optional[str]) -> str:
    dev = (name or DEFAULT_DEVICE).strip() or DEFAULT_DEVICE
    if not _DEVICE_RE.fullmatch(dev):
        raise HTTPException(status_code=400, detail="device 只允许字母/数字/下划线/短横线")
    return dev


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "?"


def _same_origin(request: Request) -> bool:
    """CSRF 纵深防御：带 Origin 的写请求必须同源（没有 Origin 的是脚本/设备，放行）。

    反代有时会把 Host 改成内部地址，所以也接受 ``X-Forwarded-Host``。
    """
    origin = request.headers.get("origin")
    if not origin:
        return True
    netloc = urlparse(origin).netloc.lower()
    if not netloc:
        return False
    allowed = {
        h.lower()
        for h in (request.headers.get("host", ""), request.headers.get("x-forwarded-host", ""))
        if h
    }
    return netloc in allowed


@app.middleware("http")
async def csrf_guard(request: Request, call_next):
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and not _same_origin(request):
        return JSONResponse({"ok": False, "error": "跨站请求被拒绝"}, status_code=403)
    return await call_next(request)


# ------------------------------------------------------------------ 认证

def _device_token(request: Request) -> str:
    header = request.headers.get("x-kinecho-token")
    if header:
        return header.strip()
    authorization = request.headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return ""


def require_session(request: Request) -> str:
    """家长面：只认会话 cookie。"""
    token = request.cookies.get(COOKIE_NAME, "")
    if token and store.session_valid(hash_token(token)):
        return token
    raise HTTPException(status_code=401, detail="未登录")


def require_device(request: Request, device: str) -> str:
    """设备面：只认 per-device token，且令牌里的设备必须和路径一致。"""
    dev = _check_device(device)
    token = _device_token(request)
    if not token:
        raise HTTPException(status_code=401, detail="缺少设备令牌")
    row = store.device_for_token(hash_token(token))
    if not row:
        raise HTTPException(status_code=401, detail="设备令牌无效（可能已被吊销）")
    if row["id"] != dev:
        # 令牌有效但不是这条设备的：不要泄露其它设备是否存在
        raise HTTPException(status_code=403, detail="令牌与设备不匹配")
    return dev


Session = Annotated[str, Depends(require_session)]
Device = Annotated[str, Depends(require_device)]


@contextmanager
def _poll_slot(device: str):
    with _POLL_SLOTS_LOCK:
        used = _POLL_SLOTS.get(device, 0)
        if used >= MAX_POLLS_PER_DEVICE:
            raise HTTPException(status_code=429, detail="同一设备的长轮询太多了")
        _POLL_SLOTS[device] = used + 1
    try:
        yield
    finally:
        with _POLL_SLOTS_LOCK:
            left = _POLL_SLOTS.get(device, 1) - 1
            if left <= 0:
                _POLL_SLOTS.pop(device, None)
            else:
                _POLL_SLOTS[device] = left


# ------------------------------------------------------------------ 页面

@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(BASE_DIR / "static" / "index.html", media_type="text/html")


@app.get("/api/v1/health", include_in_schema=False)
async def health() -> dict:
    return {"ok": True, "service": "kinecho"}


# ------------------------------------------------------------------ 会话

class LoginBody(BaseModel):
    password: str = ""


@app.post("/api/v1/session")
async def create_session(request: Request, body: LoginBody) -> JSONResponse:
    ip = _client_ip(request)
    if not LOGIN_LIMITER.allow(f"login:{ip}", LOGIN_LIMIT, LOGIN_WINDOW_S):
        raise HTTPException(status_code=429, detail="尝试太频繁了，过几分钟再试")
    if not ADMIN.verify(body.password):
        raise HTTPException(status_code=401, detail="口令不对")
    LOGIN_LIMITER.reset(f"login:{ip}")

    token = new_token()
    expires = store.create_session(hash_token(token), SESSION_TTL_MS)
    resp = JSONResponse({"ok": True, "expires_at": expires})
    resp.set_cookie(
        COOKIE_NAME,
        token,
        max_age=SESSION_TTL_MS // 1000,
        httponly=True,
        secure=COOKIE_SECURE,
        samesite="lax",
        path="/",
    )
    return resp


@app.get("/api/v1/session")
async def session_state(request: Request) -> dict:
    """给前端探活：不用 401 也能知道要不要弹登录框。"""
    token = request.cookies.get(COOKIE_NAME, "")
    return {"ok": True, "authenticated": bool(token and store.session_valid(hash_token(token)))}


@app.delete("/api/v1/session")
async def destroy_session(request: Request) -> JSONResponse:
    token = request.cookies.get(COOKIE_NAME, "")
    if token:
        store.delete_session(hash_token(token))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE_NAME, path="/", httponly=True, secure=COOKIE_SECURE, samesite="lax")
    return resp


# ------------------------------------------------------------------ 配网

@app.post("/api/v1/devices/pair_code")
async def create_pair_code(_: Session) -> dict:
    """家长拿到一个一次性配对码，填到设备的配网页面里。"""
    code = new_pair_code()
    expires = store.issue_pair_code(hash_token(normalize_pair_code(code)), PAIR_TTL_MS)
    return {"ok": True, "code": code, "expires_at": expires, "ttl_s": PAIR_TTL_MS // 1000}


class ClaimBody(BaseModel):
    code: str = ""
    device: Optional[str] = None
    info: Optional[str] = None


@app.post("/api/v1/devices/claim")
async def claim_device(request: Request, body: ClaimBody) -> JSONResponse:
    """设备侧：用配对码换一份自己的令牌。这是唯一免认证的写接口。"""
    ip = _client_ip(request)
    if not CLAIM_LIMITER.allow(f"claim:{ip}", CLAIM_IP_LIMIT, CLAIM_WINDOW_S):
        raise HTTPException(status_code=429, detail="配对尝试太频繁了")
    if not CLAIM_LIMITER.allow("claim:global", CLAIM_GLOBAL_LIMIT, CLAIM_WINDOW_S):
        raise HTTPException(status_code=429, detail="配对尝试太频繁了")
    if not body.code.strip():
        raise HTTPException(status_code=400, detail="缺少配对码")
    if not store.consume_pair_code(hash_token(normalize_pair_code(body.code))):
        # 不区分"不存在 / 过期 / 已使用"，避免变成探测接口
        raise HTTPException(status_code=401, detail="配对码无效或已过期")

    CLAIM_LIMITER.reset(f"claim:{ip}")
    dev = _check_device(body.device)
    token = new_token()
    await run_in_threadpool(store.bind_device_token, dev, hash_token(token), body.info)
    await run_in_threadpool(store.touch_device, dev)
    return JSONResponse(
        {"ok": True, "device": dev, "token": token, "server_time": now_ms()},
        status_code=201,
    )


@app.get("/api/v1/devices")
async def list_devices(_: Session) -> dict:
    rows = await run_in_threadpool(store.list_devices)
    return {"ok": True, "devices": rows}


@app.delete("/api/v1/devices/{device}")
async def revoke_device(device: str, _: Session) -> dict:
    """吊销设备令牌：设备下次请求就是 401，不用重烧固件。"""
    ok = await run_in_threadpool(store.revoke_device, _check_device(device))
    if not ok:
        raise HTTPException(status_code=404, detail="设备不存在")
    return {"ok": True, "device": device, "revoked": True}


# ------------------------------------------------------------- 设备面（机器）

def _device_view(msg: dict, dev: str) -> dict:
    """设备面把音频地址指向设备自己的命名空间，人面接口就不必暴露给设备。"""
    out = dict(msg)
    out["audio_url"] = f"/api/v1/device/{dev}/messages/{msg['id']}/audio"
    return out


async def _read_wav_body(request: Request) -> bytes:
    declared = request.headers.get("content-length")
    if declared:
        try:
            if int(declared) > MAX_AUDIO_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail=f"录音太大（上限 {MAX_AUDIO_BYTES // 1024} KB）",
                )
        except ValueError:
            raise HTTPException(status_code=400, detail="Content-Length 不是数字")
    body = await request.body()
    if not body:
        raise HTTPException(status_code=400, detail="空请求体，应直接 POST WAV 文件内容")
    return body


@app.post("/api/v1/device/{device}/messages")
async def device_upload(device: str, request: Request, dev: Device) -> JSONResponse:
    """设备上行：孩子说的话。"""
    body = await _read_wav_body(request)
    try:
        msg = await run_in_threadpool(
            store.create_message, device=dev, direction=DIRECTION_UP, audio=body
        )
    except WavError as exc:
        raise HTTPException(status_code=415, detail=f"不是合法 WAV：{exc}") from exc
    return JSONResponse({"ok": True, "message": _device_view(msg, dev)}, status_code=201)


@app.get("/api/v1/device/{device}/inbox")
async def device_inbox(
    device: str,
    dev: Device,
    after: int = Query(0, ge=0),
    wait: int = Query(0, ge=0, le=MAX_POLL_SECONDS),
    limit: int = Query(16, ge=1, le=32),
) -> dict:
    """长轮询：没有新留言就挂起到 ``wait`` 秒（默认 0 = 立即返回）。

    ``limit`` 让设备压住单次响应大小（固件那边解析缓冲区有限）。
    """
    deadline = time.monotonic() + wait
    await run_in_threadpool(store.touch_device, dev, True)

    slot = _poll_slot(dev) if wait > 0 else nullcontext()
    with slot:
        while True:
            rows = await run_in_threadpool(store.inbox, dev, after, limit)
            remaining = deadline - time.monotonic()
            if rows or remaining <= 0:
                cursor = max([r["id"] for r in rows], default=after)
                return {
                    "ok": True,
                    "messages": [_device_view(r, dev) for r in rows],
                    "cursor": cursor,
                    "wait_ms": int(max(0.0, wait - max(0.0, remaining)) * 1000),
                    "server_time": now_ms(),
                }
            await asyncio.sleep(min(0.25, remaining))


@app.get("/api/v1/device/{device}/messages/{msg_id}/audio")
async def device_audio(device: str, msg_id: int, dev: Device) -> FileResponse:
    msg = await run_in_threadpool(store.get_message, msg_id, False, dev)
    path = store.audio_path(msg_id, dev)
    if not msg or path is None:
        raise HTTPException(status_code=404, detail="消息不存在")
    if not path.exists():
        raise HTTPException(status_code=410, detail="音频文件已被清理")
    return FileResponse(path, media_type=msg["mime"])


@app.get("/api/v1/device/{device}/latest")
async def device_latest(device: str, dev: Device) -> dict:
    """该设备最新一条**下行**留言的 id（不管播没播过）。

    固件长按 KEY2 “重播最新一条”用它：重启后本地队列是空的，
    靠这个接口能立刻知道该播哪一条。
    """
    msg = await run_in_threadpool(store.latest_message, dev)
    if not msg:
        return {"ok": True, "id": 0}
    return {"ok": True, "id": msg["id"], "message": _device_view(msg, dev)}


@app.post("/api/v1/device/{device}/messages/{msg_id}/played")
async def device_mark_played(device: str, msg_id: int, dev: Device) -> dict:
    """播放完成后回执；重复回执是幂等的。"""
    msg = await run_in_threadpool(store.mark_played, msg_id, dev)
    if not msg:
        raise HTTPException(status_code=404, detail="消息不存在")
    return {"ok": True, "message": _device_view(msg, dev)}


@app.post("/api/v1/device/{device}/heartbeat")
async def device_heartbeat(device: str, dev: Device, body: Optional[dict] = None) -> dict:
    await run_in_threadpool(store.touch_device, dev)
    status = await run_in_threadpool(store.device_status, dev)
    return {"ok": True, "status": status, "body": body or {}}


# ------------------------------------------------------------- 家长面（人）

async def _store_message(direction: str, device: str, body: bytes) -> JSONResponse:
    try:
        msg = await run_in_threadpool(
            store.create_message, device=device, direction=direction, audio=body
        )
    except WavError as exc:
        raise HTTPException(status_code=415, detail=f"不是合法 WAV：{exc}") from exc
    if direction == DIRECTION_DOWN:
        await run_in_threadpool(store.touch_device, device)
    return JSONResponse({"ok": True, "message": msg}, status_code=201)


@app.post("/api/v1/messages")
async def create_message(
    request: Request,
    _: Session,
    direction: str = Query("down", pattern="^(up|down)$"),
    device: Optional[str] = Query(None),
) -> JSONResponse:
    """家长网页上传留言。``direction=up`` 只允许设备面用，这里只收下行。"""
    if direction != DIRECTION_DOWN:
        raise HTTPException(status_code=400, detail="网页只能发 direction=down，上行请走设备接口")
    body = await _read_wav_body(request)
    return await _store_message(DIRECTION_DOWN, _check_device(device), body)


@app.get("/api/v1/messages")
async def list_messages(
    _: Session,
    device: Optional[str] = Query(None),
    direction: Optional[str] = Query(None, pattern="^(up|down)$"),
    after: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    unplayed_only: bool = Query(False),
) -> dict:
    rows = await run_in_threadpool(
        store.list_messages,
        _check_device(device) if device else None,
        direction,
        after,
        limit,
        unplayed_only,
    )
    return {"messages": rows, "server_time": now_ms()}


@app.get("/api/v1/messages/{msg_id}/audio")
async def get_audio(msg_id: int, _: Session) -> FileResponse:
    """浏览器 <audio> 直接播：靠同源 cookie 鉴权，URL 里不再带任何凭据。"""
    msg = await run_in_threadpool(store.get_message, msg_id)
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
async def mark_played(msg_id: int, _: Session) -> dict:
    msg = await run_in_threadpool(store.mark_played, msg_id)
    if not msg:
        raise HTTPException(status_code=404, detail="消息不存在")
    return {"ok": True, "message": msg}


@app.delete("/api/v1/messages/{msg_id}")
async def delete_message(msg_id: int, _: Session) -> dict:
    ok = await run_in_threadpool(store.delete_message, msg_id)
    if not ok:
        raise HTTPException(status_code=404, detail="消息不存在")
    return {"ok": True, "id": msg_id}


@app.delete("/api/v1/messages")
async def purge_messages(_: Session, device: Optional[str] = Query(None)) -> dict:
    """一键清除某设备的全部留言（文件同时删除，不可恢复）。"""
    n = await run_in_threadpool(store.purge_device, _check_device(device))
    return {"ok": True, "deleted": n}


@app.get("/api/v1/status")
async def status(_: Session, device: Optional[str] = Query(None)) -> dict:
    dev = _check_device(device)
    one = await run_in_threadpool(store.device_status, dev)
    return {"ok": True, "devices": [one]}


# ------------------------------------------------------------------ 命令行

if __name__ == "__main__":  # pragma: no cover - 手动起服务用
    import uvicorn

    uvicorn.run(
        app,
        host=os.environ.get("KINECHO_HOST", "0.0.0.0"),
        port=int(os.environ.get("KINECHO_PORT", "8000")),
        proxy_headers=True,
    )
