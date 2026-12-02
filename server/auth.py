"""KinEcho 认证原语：口令派生、会话令牌、设备令牌、配对码、限速。

刻意只用标准库：
- ``hashlib.scrypt`` 做口令派生（内存硬，抗 GPU 暴力破解），不引 argon2-cffi；
- ``secrets`` 出随机令牌，``hmac.compare_digest`` 做常量时间比较；
- 限速是进程内滑动窗口——单进程 uvicorn 够用，多 worker 的话要在反代侧做。

约定：
- **家长口令**只在内存里存派生值，永远不落盘、不进日志；
- **会话令牌**和**设备令牌**在库里只存 sha256，库被拖走不等于被接管；
- **配对码**短（40 bit），所以一次性 + 10 分钟 TTL + 严格限速，三者缺一不可。
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time

COOKIE_NAME = "kinecho_sess"

# 去掉 0/O/1/I/L 等易混字符的 Base32，家长要照着念/抄
_PAIR_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
PAIR_CODE_LEN = 8


# ------------------------------------------------------------------ 口令

def derive_password(password: str, salt: bytes, n: int = 1 << 15, r: int = 8, p: int = 1) -> bytes:
    """scrypt 派生。n=2^15, r=8 → 32 MB 内存，小 VPS 上约 100 ms。"""
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=32,
        maxmem=128 * n * r + 16 * 1024 * 1024,
    )


class AdminPassword:
    """管理员口令：启动时派生一次，登录时再做一次相同派生并常量时间比较。"""

    def __init__(self, password: str, n: int = 1 << 15, r: int = 8, p: int = 1):
        self._salt = secrets.token_bytes(16)
        self._n, self._r, self._p = n, r, p
        self._expected = derive_password(password, self._salt, n, r, p)

    def verify(self, candidate: str) -> bool:
        if not candidate:
            return False
        got = derive_password(candidate, self._salt, self._n, self._r, self._p)
        return hmac.compare_digest(got, self._expected)

    @staticmethod
    def strength_warning(password: str) -> str | None:
        if len(password) < 16:
            return f"管理员口令只有 {len(password)} 个字符，建议 ≥ 16（可用 `python server/genpass.py` 生成）"
        return None


# ------------------------------------------------------------------ 令牌

def new_token() -> str:
    """256 bit 随机令牌（设备令牌 / 会话令牌共用）。"""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# ------------------------------------------------------------------ 配对码

def new_pair_code() -> str:
    """8 位 Base32（40 bit），返回带连字符的展示形式 ABCD-EFGH。"""
    raw = "".join(secrets.choice(_PAIR_ALPHABET) for _ in range(PAIR_CODE_LEN))
    return f"{raw[:4]}-{raw[4:]}"


def normalize_pair_code(code: str) -> str:
    """把用户输入收拾成纯大写字母数字：去掉连字符/空格，忽略大小写。"""
    return "".join(c for c in (code or "").upper() if c.isalnum())


# ------------------------------------------------------------------ 限速

class RateLimiter:
    """进程内滑动窗口限速。key 由调用方拼（``login:<ip>`` / ``claim:global`` …）。"""

    def __init__(self, max_keys: int = 20000):
        self._lock = threading.Lock()
        self._hits: dict[str, list[float]] = {}
        self._max_keys = max_keys

    def allow(self, key: str, limit: int, window_s: float) -> bool:
        """记一次并返回是否放行。limit <= 0 表示不限速。"""
        if limit <= 0:
            return True
        now = time.monotonic()
        with self._lock:
            hits = [t for t in self._hits.get(key, ()) if now - t < window_s]
            if len(hits) >= limit:
                self._hits[key] = hits
                return False
            hits.append(now)
            self._hits[key] = hits
            if len(self._hits) > self._max_keys:
                self._prune_locked(now, window_s)
            return True

    def reset(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)

    def _prune_locked(self, now: float, window_s: float) -> None:
        """被大量 IP 扫的时候别让字典无界增长。"""
        stale = [k for k, v in self._hits.items() if not v or now - v[-1] >= window_s]
        for k in stale:
            self._hits.pop(k, None)


def generate_password(nbytes: int = 18) -> str:
    """给人抄的口令：base32 字母表，18 字节 ≈ 144 bit。"""
    return "".join(secrets.choice(_PAIR_ALPHABET) for _ in range(nbytes * 8 // 5))
