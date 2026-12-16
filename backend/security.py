from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from collections import defaultdict, deque
from typing import Any

from backend.config import settings


def hash_password(password: str) -> str:
    """Hash password with scrypt + random 16-byte salt (no plaintext storage)."""
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return f"scrypt$16384$8$1${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        parts = stored_hash.split("$")
        if len(parts) != 6 or parts[0] != "scrypt":
            return False
        n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
        salt = bytes.fromhex(parts[4])
        expected = bytes.fromhex(parts[5])
        dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=len(expected))
        return hmac.compare_digest(dk, expected)
    except Exception:
        return False


def generate_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def hash_token(token: str) -> str:
    return hashlib.sha256((token + ":" + settings.secret_key).encode("utf-8")).hexdigest()


def canonical_payload_hash(payload: dict[str, Any]) -> str:
    import json
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def mask_account_no(account_no: str | None) -> str:
    if not account_no:
        return "****"
    s = str(account_no)
    if len(s) <= 8:
        return s[:2] + "****" + s[-2:]
    return f"{s[:4]} **** **** {s[-4:]}"


def mask_card_no(card_no: str | None) -> str:
    if not card_no:
        return "**** **** **** ****"
    digits = "".join(ch for ch in str(card_no) if ch.isdigit())
    if len(digits) < 8:
        return "****"
    return f"{digits[:4]} **** **** {digits[-4:]}"


def mask_phone(phone: str | None) -> str:
    if not phone:
        return "***"
    s = str(phone)
    if len(s) >= 7:
        return s[:3] + "****" + s[-4:]
    return "***"


def mask_email(email: str | None) -> str:
    if not email or "@" not in email:
        return "***"
    name, domain = email.split("@", 1)
    prefix = name[:2] if len(name) > 2 else name[:1]
    return f"{prefix}***@{domain}"


def mask_id_no(id_no: str | None) -> str:
    if not id_no:
        return "****"
    s = str(id_no)
    if len(s) <= 6:
        return "***"
    return s[:3] + "*" * (len(s) - 7) + s[-4:]


class SlidingWindowRateLimiter:
    """In-memory sliding window rate limiter for login and verification endpoints."""

    def __init__(self, max_attempts: int = 10, window_seconds: int = 300) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._buckets: dict[str, deque[float]] = defaultdict(deque)

    def check_and_record(self, key: str) -> tuple[bool, int]:
        now = time.monotonic()
        q = self._buckets[key]
        while q and now - q[0] > self.window_seconds:
            q.popleft()
        if len(q) >= self.max_attempts:
            retry_after = max(1, int(self.window_seconds - (now - q[0])))
            return False, retry_after
        q.append(now)
        return True, 0

    def reset(self, key: str) -> None:
        self._buckets.pop(key, None)


login_rate_limiter = SlidingWindowRateLimiter(max_attempts=15, window_seconds=300)
verify_rate_limiter = SlidingWindowRateLimiter(max_attempts=20, window_seconds=300)
