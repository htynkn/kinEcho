"""KinEcho 服务端存储层：SQLite 元数据 + 磁盘 WAV 文件。

设计原则：
- 一条消息 = 一个 WAV 文件 + 一行元数据，文件落在 ``<data_dir>/<device>/<id>.wav``；
- 只用标准库 sqlite3（同步），由 FastAPI 的线程池调用，不引 ORM；
- 所有时间戳都是 UTC epoch 毫秒（int），前端负责转本地时间；
- 删除是软删除（``deleted_at``），同时删掉文件；列表查询默认过滤已删除。
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path

DIRECTION_UP = "up"      # 设备 -> 服务端（孩子说的话）
DIRECTION_DOWN = "down"  # 服务端 -> 设备（父母说的话）

# 单条录音上限：16 kHz / 单声道 / 16 bit ≈ 32 KB/s，2 MB 约 65 秒
MAX_AUDIO_BYTES = 2 * 1024 * 1024
# WAV 头解析只读前 4 KB，拒绝异常大/畸形头
_MAX_HEADER_SCAN = 4096


def now_ms() -> int:
    return int(time.time() * 1000)


@dataclass
class WavInfo:
    sample_rate: int
    channels: int
    bits: int
    duration_ms: int
    frames: int


class WavError(ValueError):
    """上传内容不是可理解的 WAV。"""


def parse_wav_header(head: bytes, file_size: int) -> WavInfo:
    """从 RIFF 头解析采样参数，用于生成消息列表里的时长。

    设备端是自己写的 44 字节头，浏览器端也是自己编码的，都走 PCM/RIFF，
    所以这里只需要处理标准 ``RIFF....WAVE`` + ``fmt `` + ``data`` 三种 chunk。
    """
    if len(head) < 12 or head[0:4] != b"RIFF" or head[8:12] != b"WAVE":
        raise WavError("不是 RIFF/WAVE 文件")

    pos = 12
    fmt: tuple[int, int, int, int] | None = None  # (audio_format, channels, rate, bits)
    data_offset = None
    data_size = None
    while pos + 8 <= len(head):
        cid = head[pos:pos + 4]
        size = int.from_bytes(head[pos + 4:pos + 8], "little")
        body = pos + 8
        if cid == b"fmt " and body + 16 <= len(head):
            audio_format = int.from_bytes(head[body:body + 2], "little")
            channels = int.from_bytes(head[body + 2:body + 4], "little")
            rate = int.from_bytes(head[body + 4:body + 8], "little")
            bits = int.from_bytes(head[body + 14:body + 16], "little")
            fmt = (audio_format, channels, rate, bits)
        elif cid == b"data":
            data_offset = body
            # data size 字段可能是 0xFFFFFFFF（流式写入），用实际文件长度兜底
            data_size = size if 0 < size <= file_size - body else file_size - body
            break
        pos = body + size + (size & 1)

    if fmt is None or data_offset is None:
        raise WavError("缺少 fmt / data chunk")
    audio_format, channels, rate, bits = fmt
    if audio_format not in (1, 0xFFFE):
        raise WavError(f"不支持的编码格式 {audio_format}（只接受 PCM）")
    if channels < 1 or rate < 8000 or bits not in (8, 16, 24, 32):
        raise WavError(f"采样参数不合理：{channels}ch {rate}Hz {bits}bit")
    block_align = channels * bits // 8
    frames = data_size // block_align if block_align else 0
    return WavInfo(
        sample_rate=rate,
        channels=channels,
        bits=bits,
        duration_ms=int(frames * 1000 / rate) if rate else 0,
        frames=frames,
    )


def encode_wav(pcm: bytes, sample_rate: int = 16000, channels: int = 1, bits: int = 16) -> bytes:
    """把裸 PCM 包成 44 字节头的 WAV（测试与模拟设备用）。"""
    block_align = channels * bits // 8
    byte_rate = sample_rate * block_align
    header = (
        b"RIFF" + (36 + len(pcm)).to_bytes(4, "little") + b"WAVE"
        + b"fmt " + (16).to_bytes(4, "little")
        + (1).to_bytes(2, "little") + channels.to_bytes(2, "little")
        + sample_rate.to_bytes(4, "little") + byte_rate.to_bytes(4, "little")
        + block_align.to_bytes(2, "little") + bits.to_bytes(2, "little")
        + b"data" + len(pcm).to_bytes(4, "little")
    )
    return header + pcm


class Store:
    def __init__(self, data_dir: str | Path, db_path: str | Path | None = None):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = Path(db_path) if db_path else self.data_dir / "kinecho.db"
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.db_path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        # HTTP(:8000) 与 HTTPS(:8443) 是两个进程共用同一个库，写冲突时等一下别直接报错
        self._db.execute("PRAGMA busy_timeout=5000")
        self._init_schema()

    # ---------------------------------------------------------------- schema

    def _init_schema(self) -> None:
        with self._lock, self._db:
            self._db.executescript(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    device      TEXT    NOT NULL,
                    direction   TEXT    NOT NULL CHECK (direction IN ('up', 'down')),
                    mime        TEXT    NOT NULL DEFAULT 'audio/wav',
                    size        INTEGER NOT NULL,
                    duration_ms INTEGER NOT NULL DEFAULT 0,
                    sample_rate INTEGER NOT NULL DEFAULT 16000,
                    channels    INTEGER NOT NULL DEFAULT 1,
                    file        TEXT    NOT NULL,
                    created_at  INTEGER NOT NULL,
                    played_at   INTEGER,
                    deleted_at  INTEGER
                );
                CREATE INDEX IF NOT EXISTS idx_messages_fetch
                    ON messages (device, direction, id);
                CREATE TABLE IF NOT EXISTS devices (
                    id        TEXT PRIMARY KEY,
                    last_seen INTEGER,
                    last_poll INTEGER,
                    info      TEXT
                );
                CREATE TABLE IF NOT EXISTS pair_codes (
                    code_hash  TEXT PRIMARY KEY,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    used_at    INTEGER
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL
                );
                """
            )
            # 老库升级：devices 原来是 last_seen/last_poll 的裸表，加设备令牌列
            self._ensure_columns(
                "devices",
                {"token_sha256": "TEXT", "created_at": "INTEGER NOT NULL DEFAULT 0"},
            )
            self._db.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_devices_token ON devices (token_sha256)"
            )
            self._db.execute(
                "CREATE INDEX IF NOT EXISTS idx_sessions_expiry ON sessions (expires_at)"
            )

    def _ensure_columns(self, table: str, columns: dict[str, str]) -> None:
        """SQLite 没有 ADD COLUMN IF NOT EXISTS，只能先查 table_info 再补。"""
        have = {row["name"] for row in self._db.execute(f"PRAGMA table_info({table})")}
        for name, decl in columns.items():
            if name not in have:
                self._db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")

    # ---------------------------------------------------------------- 消息

    def create_message(
        self,
        *,
        device: str,
        direction: str,
        audio: bytes,
        client_ts: int | None = None,
    ) -> dict:
        """落盘 + 入库，返回消息 dict。audio 必须是完整 WAV。"""
        if direction not in (DIRECTION_UP, DIRECTION_DOWN):
            raise ValueError("direction 只能是 up / down")
        if not audio:
            raise WavError("空文件")
        if len(audio) > MAX_AUDIO_BYTES:
            raise WavError(f"录音超过上限 {MAX_AUDIO_BYTES // 1024} KB")

        info = parse_wav_header(audio[:_MAX_HEADER_SCAN], len(audio))
        created_at = now_ms()
        device_dir = self.data_dir / _safe_name(device)
        device_dir.mkdir(parents=True, exist_ok=True)

        with self._lock, self._db:
            cur = self._db.execute(
                """INSERT INTO messages
                   (device, direction, size, duration_ms, sample_rate, channels, file, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, '', ?)""",
                (device, direction, len(audio), info.duration_ms, info.sample_rate,
                 info.channels, created_at),
            )
            msg_id = int(cur.lastrowid)
            rel = f"{_safe_name(device)}/{msg_id}.wav"
            (self.data_dir / rel).write_bytes(audio)
            self._db.execute("UPDATE messages SET file = ? WHERE id = ?", (rel, msg_id))
            self._touch_device_locked(device, seen=True)
        return self.get_message(msg_id)  # type: ignore[return-value]

    def get_message(
        self, msg_id: int, include_deleted: bool = False, device: str | None = None
    ) -> dict | None:
        """``device`` 不为空时连带校验归属，设备面接口一律要带。"""
        sql = "SELECT * FROM messages WHERE id = ?"
        args: list = [msg_id]
        if not include_deleted:
            sql += " AND deleted_at IS NULL"
        if device is not None:
            sql += " AND device = ?"
            args.append(device)
        with self._lock:
            row = self._db.execute(sql, args).fetchone()
        return _row_to_message(row) if row else None

    def audio_path(self, msg_id: int, device: str | None = None) -> Path | None:
        sql = "SELECT file FROM messages WHERE id = ? AND deleted_at IS NULL"
        args: list = [msg_id]
        if device is not None:
            sql += " AND device = ?"
            args.append(device)
        with self._lock:
            row = self._db.execute(sql, args).fetchone()
        return (self.data_dir / row["file"]) if row else None

    def list_messages(
        self,
        device: str | None = None,
        direction: str | None = None,
        after: int = 0,
        limit: int = 100,
        unplayed_only: bool = False,
    ) -> list[dict]:
        sql = "SELECT * FROM messages WHERE deleted_at IS NULL AND id > ?"
        args: list = [after]
        if device:
            sql += " AND device = ?"
            args.append(device)
        if direction:
            sql += " AND direction = ?"
            args.append(direction)
        if unplayed_only:
            sql += " AND played_at IS NULL"
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(max(1, min(limit, 500)))
        with self._lock:
            rows = self._db.execute(sql, args).fetchall()
        return [_row_to_message(r) for r in rows]

    def inbox(self, device: str, after: int = 0, limit: int = 16) -> list[dict]:
        """设备待播放队列：下行的、还没播放过的、id 比游标新的，按时间正序。"""
        with self._lock:
            rows = self._db.execute(
                """SELECT * FROM messages
                   WHERE device = ? AND direction = 'down' AND deleted_at IS NULL
                     AND played_at IS NULL AND id > ?
                   ORDER BY id ASC LIMIT ?""",
                (device, after, max(1, min(limit, 32))),
            ).fetchall()
        return [_row_to_message(r) for r in rows]

    def latest_message(self, device: str, direction: str = DIRECTION_DOWN) -> dict | None:
        """该设备最新一条指定方向的消息（不管听过/播过没有）。

        设备长按 KEY2 “重播最新一条”用的就是这个。必须是**下行**：否则孩子
        刚说完一句时，重播会把自己刚才的录音再放一遍。
        """
        with self._lock:
            row = self._db.execute(
                """SELECT * FROM messages
                   WHERE device = ? AND direction = ? AND deleted_at IS NULL
                   ORDER BY id DESC LIMIT 1""",
                (device, direction),
            ).fetchone()
        return _row_to_message(row) if row else None

    def mark_played(self, msg_id: int, device: str | None = None) -> dict | None:
        sql = "UPDATE messages SET played_at = ? WHERE id = ? AND played_at IS NULL"
        args: list = [now_ms(), msg_id]
        if device is not None:
            sql += " AND device = ?"
            args.append(device)
        with self._lock, self._db:
            self._db.execute(sql, args)
        return self.get_message(msg_id, device=device)

    def delete_message(self, msg_id: int, device: str | None = None) -> bool:
        sql = "SELECT file FROM messages WHERE id = ? AND deleted_at IS NULL"
        args: list = [msg_id]
        if device is not None:
            sql += " AND device = ?"
            args.append(device)
        with self._lock, self._db:
            row = self._db.execute(sql, args).fetchone()
            if not row:
                return False
            self._db.execute("UPDATE messages SET deleted_at = ? WHERE id = ?", (now_ms(), msg_id))
        _unlink_quietly(self.data_dir / row["file"])
        return True

    def purge_older_than(self, cutoff_ms: int) -> int:
        """留存策略：硬删除 ``created_at < cutoff`` 的消息和文件。"""
        with self._lock, self._db:
            rows = self._db.execute(
                "SELECT id, file FROM messages WHERE created_at < ?", (cutoff_ms,)
            ).fetchall()
            if rows:
                self._db.executemany(
                    "DELETE FROM messages WHERE id = ?", [(r["id"],) for r in rows]
                )
        for r in rows:
            _unlink_quietly(self.data_dir / r["file"])
        return len(rows)

    def purge_device(self, device: str) -> int:
        """一键清除：软删除该设备的所有消息并删文件。"""
        with self._lock, self._db:
            rows = self._db.execute(
                "SELECT id, file FROM messages WHERE device = ? AND deleted_at IS NULL", (device,)
            ).fetchall()
            ts = now_ms()
            self._db.executemany(
                "UPDATE messages SET deleted_at = ? WHERE id = ?", [(ts, r["id"]) for r in rows]
            )
        for r in rows:
            _unlink_quietly(self.data_dir / r["file"])
        return len(rows)

    # ------------------------------------------------------------ 设备身份

    def bind_device_token(
        self, device: str, token_sha256: str, info: str | None = None
    ) -> dict:
        """claim 成功：登记设备并写入令牌哈希（同一个 id 重复 claim 换新令牌）。"""
        ts = now_ms()
        with self._lock, self._db:
            self._db.execute(
                "INSERT OR IGNORE INTO devices (id, created_at) VALUES (?, ?)", (device, ts)
            )
            self._db.execute(
                """UPDATE devices SET token_sha256 = ?, last_seen = ?,
                          info = COALESCE(?, info),
                          created_at = CASE WHEN created_at = 0 THEN ? ELSE created_at END
                   WHERE id = ?""",
                (token_sha256, ts, info, ts, device),
            )
        return {"id": device, "created_at": ts}

    def device_for_token(self, token_sha256: str) -> dict | None:
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM devices WHERE token_sha256 = ?", (token_sha256,)
            ).fetchone()
        return _row_to_device(row) if row else None

    def list_devices(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT id FROM devices ORDER BY created_at, id").fetchall()
        return [self.device_status(r["id"]) for r in rows]

    def revoke_device(self, device: str) -> bool:
        """吊销设备令牌；已发出去的消息保留，设备下次请求就 401。"""
        with self._lock, self._db:
            cur = self._db.execute(
                "UPDATE devices SET token_sha256 = NULL WHERE id = ?", (device,)
            )
            return cur.rowcount > 0

    # ------------------------------------------------------------ 配对码/会话

    def issue_pair_code(self, code_hash: str, ttl_ms: int) -> int:
        """存一个一次性的配对码哈希，返回过期时间戳。"""
        ts = now_ms()
        expires = ts + ttl_ms
        with self._lock, self._db:
            self._db.execute(
                "DELETE FROM pair_codes WHERE expires_at < ? OR used_at IS NOT NULL", (ts,)
            )
            self._db.execute(
                "INSERT INTO pair_codes (code_hash, created_at, expires_at) VALUES (?, ?, ?)",
                (code_hash, ts, expires),
            )
        return expires

    def consume_pair_code(self, code_hash: str) -> bool:
        """原子取用：同一条配对码只有一个请求能成功。"""
        ts = now_ms()
        with self._lock, self._db:
            cur = self._db.execute(
                """UPDATE pair_codes SET used_at = ?
                   WHERE code_hash = ? AND used_at IS NULL AND expires_at > ?""",
                (ts, code_hash, ts),
            )
            return cur.rowcount > 0

    def create_session(self, token_hash: str, ttl_ms: int) -> int:
        ts = now_ms()
        expires = ts + ttl_ms
        with self._lock, self._db:
            self._db.execute("DELETE FROM sessions WHERE expires_at < ?", (ts,))
            self._db.execute(
                "INSERT OR REPLACE INTO sessions (token_hash, created_at, expires_at)"
                " VALUES (?, ?, ?)",
                (token_hash, ts, expires),
            )
        return expires

    def session_valid(self, token_hash: str) -> bool:
        with self._lock:
            row = self._db.execute(
                "SELECT 1 FROM sessions WHERE token_hash = ? AND expires_at > ?",
                (token_hash, now_ms()),
            ).fetchone()
        return bool(row)

    def delete_session(self, token_hash: str) -> None:
        with self._lock, self._db:
            self._db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))

    # ---------------------------------------------------------------- 设备

    def touch_device(self, device: str, poll: bool = False) -> None:
        with self._lock, self._db:
            self._touch_device_locked(device, seen=True, poll=poll)

    def _touch_device_locked(self, device: str, seen: bool = False, poll: bool = False) -> None:
        ts = now_ms()
        self._db.execute("INSERT OR IGNORE INTO devices (id, last_seen) VALUES (?, ?)", (device, ts))
        sets, args = [], []
        if seen:
            sets.append("last_seen = ?")
            args.append(ts)
        if poll:
            sets.append("last_poll = ?")
            args.append(ts)
        if sets:
            args.append(device)
            self._db.execute(f"UPDATE devices SET {', '.join(sets)} WHERE id = ?", args)

    def device_status(self, device: str, online_window_ms: int = 90_000) -> dict:
        with self._lock:
            row = self._db.execute("SELECT * FROM devices WHERE id = ?", (device,)).fetchone()
            pending = self._db.execute(
                """SELECT COUNT(*) AS n FROM messages
                   WHERE device = ? AND direction = 'down' AND deleted_at IS NULL
                     AND played_at IS NULL""",
                (device,),
            ).fetchone()["n"]
            unseen = self._db.execute(
                """SELECT COUNT(*) AS n FROM messages
                   WHERE device = ? AND direction = 'up' AND deleted_at IS NULL
                     AND played_at IS NULL""",
                (device,),
            ).fetchone()["n"]
            total = self._db.execute(
                "SELECT COUNT(*) AS n FROM messages WHERE deleted_at IS NULL"
            ).fetchone()["n"]
            bytes_used = self._db.execute(
                "SELECT COALESCE(SUM(size), 0) AS n FROM messages WHERE deleted_at IS NULL"
            ).fetchone()["n"]
        now = now_ms()
        last_seen = row["last_seen"] if row else None
        last_poll = row["last_poll"] if row else None
        newest = max([t for t in (last_seen, last_poll) if t] or [0])
        return {
            "device": device,
            "online": bool(newest and now - newest < online_window_ms),
            "last_seen": last_seen,
            "last_poll": last_poll,
            "pending_to_device": pending,
            "pending_to_web": unseen,
            "messages": total,
            "bytes": bytes_used,
            "server_time": now,
        }

    def close(self) -> None:
        with self._lock:
            self._db.close()


def _row_to_device(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "created_at": row["created_at"],
        "last_seen": row["last_seen"],
        "last_poll": row["last_poll"],
        "info": row["info"],
    }


def _row_to_message(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "device": row["device"],
        "direction": row["direction"],
        "mime": row["mime"],
        "size": row["size"],
        "duration_ms": row["duration_ms"],
        "sample_rate": row["sample_rate"],
        "channels": row["channels"],
        "created_at": row["created_at"],
        "played_at": row["played_at"],
        "audio_url": f"/api/v1/messages/{row['id']}/audio",
    }


def _safe_name(name: str) -> str:
    """设备名只允许 [A-Za-z0-9_-]，避免路径穿越。"""
    cleaned = "".join(c for c in name if c.isalnum() or c in "-_")
    return cleaned[:64] or "device"


def _unlink_quietly(path: Path) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
