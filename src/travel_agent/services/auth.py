from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable
from urllib.parse import urlparse


SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
MIN_PASSWORD_LENGTH = 8


def _b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _b64decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def hash_password(password: str) -> str:
    """Return a self-describing scrypt hash safe to store in `.env`."""

    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"密码至少需要 {MIN_PASSWORD_LENGTH} 个字符")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
    )
    return (
        f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}"
        f"${_b64encode(salt)}${_b64encode(digest)}"
    )


def _parse_hash(encoded: str) -> tuple[int, int, int, bytes, bytes] | None:
    parts = encoded.split("$")
    if len(parts) != 6 or parts[0] != "scrypt":
        return None
    try:
        n, r, p = (int(parts[1]), int(parts[2]), int(parts[3]))
        salt = _b64decode(parts[4])
        expected = _b64decode(parts[5])
    except (ValueError, TypeError):
        return None
    if n <= 0 or r <= 0 or p <= 0 or not salt or not expected:
        return None
    return n, r, p, salt, expected


def is_valid_password_hash(encoded: str) -> bool:
    """Cheap structural validation so a typo fails at startup, not at login."""

    parsed = _parse_hash(encoded)
    if parsed is None:
        return False
    n, r, p, salt, expected = parsed
    return (
        4096 <= n <= 1 << 20
        and 1 <= r <= 32
        and 1 <= p <= 16
        and len(salt) >= 8
        and len(expected) >= 16
    )


def verify_password(password: str, encoded: str) -> bool:
    """Constant-time password verification; malformed hashes fail closed."""

    if not password or not encoded:
        return False
    parsed = _parse_hash(encoded)
    if parsed is None:
        return False
    n, r, p, salt, expected = parsed
    try:
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=len(expected),
        )
    except (ValueError, MemoryError):
        return False
    return hmac.compare_digest(actual, expected)


def safe_next_path(value: str | None, *, default: str = "/") -> str:
    """Only allow same-site absolute paths as post-login destinations."""

    if (
        not value
        or not value.startswith("/")
        or value.startswith("//")
        or "\\" in value
        or any(char in value for char in "\r\n")
    ):
        return default
    parsed = urlparse(value)
    if parsed.scheme or parsed.netloc:
        return default
    return value


class LoginThrottle:
    """In-memory sliding-window limiter for password guessing."""

    def __init__(
        self,
        *,
        max_failures: int = 5,
        window_seconds: float = 600.0,
        lock_seconds: float = 300.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.max_failures = max(1, max_failures)
        self.window_seconds = max(1.0, window_seconds)
        self.lock_seconds = max(1.0, lock_seconds)
        self._clock = clock
        self._failures: dict[str, deque[float]] = {}
        self._locked_until: dict[str, float] = {}
        self._lock = threading.Lock()

    def retry_after(self, key: str) -> float:
        now = self._clock()
        with self._lock:
            locked_until = self._locked_until.get(key, 0.0)
            if locked_until > now:
                return locked_until - now
            if locked_until:
                self._locked_until.pop(key, None)
            bucket = self._failures.get(key)
            if bucket is not None:
                self._prune(bucket, now)
                if not bucket:
                    self._failures.pop(key, None)
            return 0.0

    def record_failure(self, key: str) -> float:
        now = self._clock()
        with self._lock:
            bucket = self._failures.setdefault(key, deque())
            self._prune(bucket, now)
            bucket.append(now)
            if len(bucket) < self.max_failures:
                return 0.0
            self._failures.pop(key, None)
            self._locked_until[key] = now + self.lock_seconds
            return self.lock_seconds

    def reset(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)
            self._locked_until.pop(key, None)

    def _prune(self, bucket: deque[float], now: float) -> None:
        cutoff = now - self.window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
