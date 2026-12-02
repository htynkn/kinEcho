"""服务端接口测试：pytest server/tests -q

覆盖两个认证面：家长面（会话 cookie）和设备面（per-device token）。
用 FastAPI 的 TestClient，数据目录放临时目录，不依赖真实端口和麦克风。
"""

from __future__ import annotations

import importlib
import pathlib
import sys
import threading
import time
from types import SimpleNamespace

import pytest

SERVER_DIR = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVER_DIR))
sys.path.insert(0, str(SERVER_DIR / "tools"))

from sim_device import make_voice_wav  # noqa: E402

ADMIN_PW = "test-admin-password-0123456789"
DEVICE = "kinecho"


def make_wav(seconds: float = 0.5, rate: int = 16000) -> bytes:
    return make_voice_wav(seconds, rate)


@pytest.fixture()
def k(tmp_path, monkeypatch):
    monkeypatch.setenv("KINECHO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("KINECHO_ADMIN_PASSWORD", ADMIN_PW)
    monkeypatch.setenv("KINECHO_COOKIE_SECURE", "0")  # TestClient 走 http
    monkeypatch.setenv("KINECHO_DEVICE_ID", DEVICE)
    monkeypatch.setenv("KINECHO_SCRYPT_N", "4096")    # 测试别为了哈希等 100 ms
    monkeypatch.setenv("KINECHO_RETENTION_DAYS", "0")
    # 每个用例一份干净的模块状态（限速器、长轮询计数都在模块级）
    for mod in ("app", "store", "auth"):
        sys.modules.pop(mod, None)
    app_module = importlib.import_module("app")
    from fastapi.testclient import TestClient

    with TestClient(app_module.app) as authed:
        resp = authed.post("/api/v1/session", json={"password": ADMIN_PW})
        assert resp.status_code == 200, resp.text
        yield SimpleNamespace(
            app=app_module,
            store=app_module.store,
            client=authed,                        # 家长面：登进来过
            anon=TestClient(app_module.app),      # 谁都不认的裸客户端
        )


# ------------------------------------------------------------------ 工具

def login(k, password: str = ADMIN_PW):
    return k.client.post("/api/v1/session", json={"password": password})


def pair_code(k) -> str:
    resp = k.client.post("/api/v1/devices/pair_code")
    assert resp.status_code == 200, resp.text
    return resp.json()["code"]


def claim(k, device: str = DEVICE) -> str:
    resp = k.anon.post("/api/v1/devices/claim", json={"code": pair_code(k), "device": device})
    assert resp.status_code == 201, resp.text
    return resp.json()["token"]


def dev_headers(token: str) -> dict:
    return {"X-KinEcho-Token": token}


def dev_upload(k, token: str, device: str = DEVICE, seconds: float = 0.5) -> dict:
    resp = k.anon.post(
        f"/api/v1/device/{device}/messages",
        content=make_wav(seconds),
        headers={**dev_headers(token), "Content-Type": "audio/wav"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["message"]


def web_upload(k, seconds: float = 0.5) -> dict:
    resp = k.client.post(
        "/api/v1/messages?direction=down",
        content=make_wav(seconds),
        headers={"Content-Type": "audio/wav"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["message"]


# ------------------------------------------------------------------ 基础

def test_health_no_auth(k):
    assert k.anon.get("/api/v1/health").status_code == 200


def test_docs_closed_by_default(k):
    assert k.anon.get("/api/openapi.json").status_code == 404
    assert k.anon.get("/api/docs").status_code == 404


def test_session_lifecycle(k):
    assert k.anon.get("/api/v1/session").json()["authenticated"] is False
    assert login(k, "wrong-password").status_code == 401

    resp = login(k)
    assert resp.status_code == 200
    cookie = resp.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie

    assert k.client.get("/api/v1/session").json()["authenticated"] is True

    assert k.client.delete("/api/v1/session").status_code == 200
    assert k.client.get("/api/v1/session").json()["authenticated"] is False
    assert k.client.get("/api/v1/messages").status_code == 401


def test_logout_really_kills_server_side_session(k):
    """会话存在服务端，删掉行以后旧 cookie 立刻失效（不是等过期）。"""
    token = k.client.cookies.get("kinecho_sess")
    assert token
    k.client.delete("/api/v1/session")
    resp = k.anon.get("/api/v1/messages", headers={"Cookie": f"kinecho_sess={token}"})
    assert resp.status_code == 401


def test_session_required_on_human_plane(k):
    for path in ("/api/v1/messages", "/api/v1/status", "/api/v1/devices"):
        assert k.anon.get(path).status_code == 401, path


def test_query_token_no_longer_accepted(k):
    """老接口 ?token= 必须彻底失效，凭据不能进 URL。"""
    assert k.anon.get(f"/api/v1/messages?token={ADMIN_PW}").status_code == 401
    msg = web_upload(k)
    assert k.anon.get(f"/api/v1/messages/{msg['id']}/audio?token={ADMIN_PW}").status_code == 401


# ------------------------------------------------------------------ 家长面

def test_web_upload_list_download(k):
    msg = web_upload(k, 1.0)
    assert msg["direction"] == "down"
    assert msg["duration_ms"] == pytest.approx(1000, abs=60)
    assert msg["sample_rate"] == 16000

    listing = k.client.get("/api/v1/messages").json()["messages"]
    assert [m["id"] for m in listing] == [msg["id"]]

    audio = k.client.get(msg["audio_url"])  # 靠 cookie，URL 干净
    assert audio.status_code == 200
    assert audio.content[:4] == b"RIFF"
    assert int.from_bytes(audio.content[40:44], "little") == len(audio.content) - 44


def test_web_cannot_send_uplink(k):
    """上行只能走设备面，网页别越权扮成孩子。"""
    resp = k.client.post(
        "/api/v1/messages?direction=up",
        content=make_wav(0.3),
        headers={"Content-Type": "audio/wav"},
    )
    assert resp.status_code == 400


def test_reject_non_wav(k):
    resp = k.client.post(
        "/api/v1/messages?direction=down",
        content=b"\x00\x01\x02not a wav at all",
        headers={"Content-Type": "audio/wav"},
    )
    assert resp.status_code == 415


def test_delete_and_purge(k):
    a = web_upload(k)
    b = web_upload(k)
    assert k.client.delete(f"/api/v1/messages/{a['id']}").status_code == 200
    assert k.client.get(a["audio_url"]).status_code == 404

    purge = k.client.delete(f"/api/v1/messages?device={DEVICE}").json()
    assert purge["deleted"] >= 1
    assert k.client.get("/api/v1/messages").json()["messages"] == []
    assert k.client.get(b["audio_url"]).status_code == 404


def test_status_counts(k):
    token = claim(k)
    dev_upload(k, token, seconds=0.3)
    web_upload(k)
    web_upload(k)
    status = k.client.get("/api/v1/status").json()["devices"][0]
    assert status["pending_to_device"] == 2
    assert status["pending_to_web"] == 1
    assert status["messages"] == 3
    assert status["online"] is True


def test_path_traversal_device_name(k):
    resp = k.client.post(
        "/api/v1/messages?direction=down&device=../../etc",
        content=make_wav(0.3),
        headers={"Content-Type": "audio/wav"},
    )
    assert resp.status_code == 400


# ------------------------------------------------------------------ 配对

def test_claim_and_revoke(k):
    token = claim(k)
    assert k.anon.get(
        f"/api/v1/device/{DEVICE}/inbox?wait=0", headers=dev_headers(token)
    ).status_code == 200

    assert k.client.delete(f"/api/v1/devices/{DEVICE}").status_code == 200
    assert k.anon.get(
        f"/api/v1/device/{DEVICE}/inbox?wait=0", headers=dev_headers(token)
    ).status_code == 401


def test_pair_code_is_single_use(k):
    code = pair_code(k)
    first = k.anon.post("/api/v1/devices/claim", json={"code": code, "device": DEVICE})
    assert first.status_code == 201
    again = k.anon.post("/api/v1/devices/claim", json={"code": code, "device": DEVICE})
    assert again.status_code == 401


def test_pair_code_accepts_sloppy_input(k):
    """家长手抄配对码，连字符和小写都得能认。"""
    code = pair_code(k)
    messy = code.replace("-", " ").lower()
    resp = k.anon.post("/api/v1/devices/claim", json={"code": messy, "device": DEVICE})
    assert resp.status_code == 201


def test_claim_bad_code_and_rate_limit(k, monkeypatch):
    k.app.CLAIM_LIMITER._hits.clear()
    assert k.anon.post(
        "/api/v1/devices/claim", json={"code": "ZZZZ-ZZZZ", "device": DEVICE}
    ).status_code == 401

    monkeypatch.setattr(k.app, "CLAIM_IP_LIMIT", 2)
    k.app.CLAIM_LIMITER.reset(f"claim:{'testclient'}")
    codes = [k.anon.post(
        "/api/v1/devices/claim", json={"code": f"AAAA-AAA{i}", "device": DEVICE}
    ).status_code for i in range(4)]
    assert 429 in codes, codes


def test_login_rate_limited(k, monkeypatch):
    monkeypatch.setattr(k.app, "LOGIN_LIMIT", 3)
    k.app.LOGIN_LIMITER.reset("login:testclient")
    codes = [login(k, "bad").status_code for _ in range(5)]
    assert codes[:3] == [401, 401, 401]
    assert codes[3] == 429, codes


# ------------------------------------------------------------------ 设备面

def test_device_inbox_and_ack(k):
    token = claim(k)
    down = web_upload(k)

    inbox = k.anon.get(
        f"/api/v1/device/{DEVICE}/inbox?wait=0&after=0", headers=dev_headers(token)
    ).json()
    assert [m["id"] for m in inbox["messages"]] == [down["id"]]
    assert inbox["cursor"] == down["id"]
    assert inbox["messages"][0]["audio_url"] == (
        f"/api/v1/device/{DEVICE}/messages/{down['id']}/audio"
    )

    audio = k.anon.get(inbox["messages"][0]["audio_url"], headers=dev_headers(token))
    assert audio.status_code == 200 and audio.content[:4] == b"RIFF"

    assert k.anon.post(
        f"/api/v1/device/{DEVICE}/messages/{down['id']}/played", headers=dev_headers(token)
    ).status_code == 200
    again = k.anon.get(
        f"/api/v1/device/{DEVICE}/inbox?wait=0&after=0", headers=dev_headers(token)
    ).json()
    assert again["messages"] == []


def test_inbox_only_down(k):
    token = claim(k)
    up = dev_upload(k, token)
    inbox = k.anon.get(
        f"/api/v1/device/{DEVICE}/inbox?wait=0", headers=dev_headers(token)
    ).json()
    assert inbox["messages"] == []
    assert up["direction"] == "up"


def test_inbox_limit_caps_response(k):
    """固件解析缓冲区有限，服务器必须能按设备请求的数量限制返回。"""
    token = claim(k)
    for _ in range(5):
        web_upload(k)
    capped = k.anon.get(
        f"/api/v1/device/{DEVICE}/inbox?wait=0&limit=2", headers=dev_headers(token)
    ).json()
    assert len(capped["messages"]) == 2
    full = k.anon.get(
        f"/api/v1/device/{DEVICE}/inbox?wait=0", headers=dev_headers(token)
    ).json()
    assert len(full["messages"]) == 5


def test_latest_is_down_only(k):
    """长按 KEY2 重播的必须是父母说的话，不能把孩子自己的录音重放一遍。"""
    token = claim(k)
    empty = k.anon.get(f"/api/v1/device/{DEVICE}/latest", headers=dev_headers(token)).json()
    assert empty["id"] == 0

    down = web_upload(k)
    latest = k.anon.get(f"/api/v1/device/{DEVICE}/latest", headers=dev_headers(token)).json()
    assert latest["id"] == down["id"]

    # 孩子又说了一句（上行 id 更大），latest 仍然指向父母那条
    dev_upload(k, token)
    latest = k.anon.get(f"/api/v1/device/{DEVICE}/latest", headers=dev_headers(token)).json()
    assert latest["id"] == down["id"]

    # 播过之后依然是"最新一条"（重播功能就是要不管听过没有）
    k.anon.post(
        f"/api/v1/device/{DEVICE}/messages/{down['id']}/played", headers=dev_headers(token)
    )
    latest = k.anon.get(f"/api/v1/device/{DEVICE}/latest", headers=dev_headers(token)).json()
    assert latest["id"] == down["id"]


def test_latest_requires_device_token(k):
    assert k.anon.get(f"/api/v1/device/{DEVICE}/latest").status_code == 401
    assert k.client.get(f"/api/v1/device/{DEVICE}/latest").status_code == 401


def test_inbox_long_poll_wakes_up(k):
    """长轮询要在新留言写入后尽快返回，不能等满 wait。"""
    token = claim(k)
    result: dict = {}

    def poller():
        body = k.anon.get(
            f"/api/v1/device/{DEVICE}/inbox?wait=8", headers=dev_headers(token)
        ).json()
        result["at"] = time.monotonic()
        result["body"] = body

    t0 = time.monotonic()
    th = threading.Thread(target=poller)
    th.start()
    time.sleep(0.8)
    web_upload(k)
    th.join(timeout=10)
    assert result.get("body"), "长轮询没有返回"
    assert result["at"] - t0 < 5, "长轮询等待过久"
    assert len(result["body"]["messages"]) == 1


def test_device_token_scoped_to_its_own_messages(k):
    """A 设备的令牌不能读 B 设备的留言，也不能用 B 的路径。"""
    token_a = claim(k, "kinecho")
    token_b = claim(k, "grandma")
    down = web_upload(k)  # 默认发到 kinecho

    assert k.anon.get(
        f"/api/v1/device/grandma/messages/{down['id']}/audio", headers=dev_headers(token_b)
    ).status_code in (403, 404)

    assert k.anon.get(
        f"/api/v1/device/grandma/inbox?wait=0", headers=dev_headers(token_a)
    ).status_code == 403

    # 自己的能读
    assert k.anon.get(
        f"/api/v1/device/kinecho/messages/{down['id']}/audio", headers=dev_headers(token_a)
    ).status_code == 200


def test_device_auth_required(k):
    assert k.anon.get(f"/api/v1/device/{DEVICE}/inbox?wait=0").status_code == 401
    assert k.anon.get(
        f"/api/v1/device/{DEVICE}/inbox?wait=0", headers=dev_headers("nope")
    ).status_code == 401
    # 家长面 cookie 不能直接当设备令牌用
    assert k.client.get(f"/api/v1/device/{DEVICE}/inbox?wait=0").status_code == 401


def test_bearer_header_also_accepted(k):
    token = claim(k)
    resp = k.anon.get(
        f"/api/v1/device/{DEVICE}/inbox?wait=0",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200


def test_device_token_not_stored_in_plaintext(k):
    token = claim(k)
    rows = k.store._db.execute("SELECT token_sha256 FROM devices").fetchall()
    stored = {r["token_sha256"] for r in rows}
    assert token not in stored
    assert len(next(iter(stored))) == 64  # sha256 hex


def test_concurrent_long_poll_capped(k, monkeypatch):
    monkeypatch.setattr(k.app, "MAX_POLLS_PER_DEVICE", 1)
    token = claim(k)
    codes: list[int] = []

    def poll():
        resp = k.anon.get(
            f"/api/v1/device/{DEVICE}/inbox?wait=3", headers=dev_headers(token)
        )
        codes.append(resp.status_code)

    th = threading.Thread(target=poll)
    th.start()
    time.sleep(0.3)
    second = k.anon.get(
        f"/api/v1/device/{DEVICE}/inbox?wait=3", headers=dev_headers(token)
    )
    assert second.status_code == 429
    web_upload(k)
    th.join(timeout=10)


# ------------------------------------------------------------------ 其它

def test_csrf_cross_origin_blocked(k):
    resp = k.client.post(
        "/api/v1/messages?direction=down",
        content=make_wav(0.3),
        headers={"Content-Type": "audio/wav", "Origin": "https://evil.example"},
    )
    assert resp.status_code == 403


def test_retention_purges_old_messages(k):
    msg = web_upload(k)
    removed = k.store.purge_older_than(msg["created_at"] + 1)
    assert removed == 1
    assert k.client.get(msg["audio_url"]).status_code == 404
