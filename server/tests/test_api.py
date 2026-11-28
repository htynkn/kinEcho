"""服务端接口测试：pytest server/tests -q

用 FastAPI 的 TestClient 起一个内存里的 app（数据目录临时目录），
不依赖真实端口，也不依赖麦克风。
"""

from __future__ import annotations

import importlib
import os
import pathlib
import sys
import threading
import time

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))


def make_wav(seconds: float = 0.5, rate: int = 16000) -> bytes:
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tools"))
    from sim_device import make_voice_wav

    return make_voice_wav(seconds, rate)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("KINECHO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("KINECHO_TOKEN", "test-token")
    monkeypatch.setenv("KINECHO_DEVICE_ID", "kinecho")
    for mod in ("app", "store"):
        sys.modules.pop(mod, None)
    app_module = importlib.import_module("app")
    from fastapi.testclient import TestClient

    with TestClient(app_module.app) as c:
        yield c


AUTH = {"Authorization": "Bearer test-token"}


def upload(client, direction: str, seconds: float = 0.5):
    resp = client.post(
        f"/api/v1/messages?direction={direction}",
        content=make_wav(seconds),
        headers={**AUTH, "Content-Type": "audio/wav"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["message"]


def test_health_no_auth(client):
    assert client.get("/api/v1/health").status_code == 200


def test_auth_required(client):
    assert client.get("/api/v1/messages").status_code == 401
    assert client.get("/api/v1/messages", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/api/v1/messages?token=test-token").status_code == 200


def test_upload_list_download(client):
    msg = upload(client, "up", 1.0)
    assert msg["direction"] == "up"
    assert msg["duration_ms"] == pytest.approx(1000, abs=60)
    assert msg["sample_rate"] == 16000

    listing = client.get("/api/v1/messages", headers=AUTH).json()["messages"]
    assert [m["id"] for m in listing] == [msg["id"]]

    audio = client.get(f"{msg['audio_url']}?token=test-token")
    assert audio.status_code == 200
    assert audio.content[:4] == b"RIFF"
    assert int.from_bytes(audio.content[40:44], "little") == len(audio.content) - 44


def test_reject_non_wav(client):
    resp = client.post(
        "/api/v1/messages?direction=up",
        content=b"\x00\x01\x02not a wav at all",
        headers={**AUTH, "Content-Type": "audio/wav"},
    )
    assert resp.status_code == 415


def test_inbox_and_ack(client):
    down = upload(client, "down")
    inbox = client.get("/api/v1/device/kinecho/inbox?wait=0&after=0", headers=AUTH).json()
    assert [m["id"] for m in inbox["messages"]] == [down["id"]]
    assert inbox["cursor"] == down["id"]

    assert client.post(f"/api/v1/messages/{down['id']}/played", headers=AUTH).status_code == 200
    again = client.get("/api/v1/device/kinecho/inbox?wait=0&after=0", headers=AUTH).json()
    assert again["messages"] == []


def test_inbox_only_down(client):
    up = upload(client, "up")
    inbox = client.get("/api/v1/device/kinecho/inbox?wait=0", headers=AUTH).json()
    assert inbox["messages"] == []
    assert up["direction"] == "up"


def test_inbox_long_poll_wakes_up(client):
    """长轮询要在新留言写入后尽快返回，不能等满 wait。"""
    result: dict = {}

    def poller():
        body = client.get("/api/v1/device/kinecho/inbox?wait=8", headers=AUTH).json()
        result["at"] = time.monotonic()
        result["body"] = body

    t0 = time.monotonic()
    th = threading.Thread(target=poller)
    th.start()
    time.sleep(0.8)
    upload(client, "down")
    th.join(timeout=10)
    assert result.get("body"), "长轮询没有返回"
    assert result["at"] - t0 < 5, "长轮询等待过久"
    assert len(result["body"]["messages"]) == 1


def test_delete_and_purge(client):
    a = upload(client, "up")
    b = upload(client, "down")
    assert client.delete(f"/api/v1/messages/{a['id']}", headers=AUTH).status_code == 200
    assert client.get(f"{a['audio_url']}?token=test-token").status_code == 404

    purge = client.delete("/api/v1/messages?device=kinecho", headers=AUTH).json()
    assert purge["deleted"] >= 1
    assert client.get("/api/v1/messages", headers=AUTH).json()["messages"] == []
    assert client.get(f"{b['audio_url']}?token=test-token").status_code == 404


def test_status_counts(client):
    upload(client, "down")
    upload(client, "down")
    upload(client, "up")
    status = client.get("/api/v1/status", headers=AUTH).json()["devices"][0]
    assert status["pending_to_device"] == 2
    assert status["pending_to_web"] == 1
    assert status["messages"] == 3
    assert status["online"] is True


def test_path_traversal_device_name(client):
    resp = client.post(
        "/api/v1/messages?direction=up&device=../../etc",
        content=make_wav(0.3),
        headers={**AUTH, "Content-Type": "audio/wav"},
    )
    assert resp.status_code == 400
