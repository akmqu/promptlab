from __future__ import annotations

import hashlib
import ipaddress
import math
import secrets
import threading
import time
from collections import deque
from collections.abc import Mapping
from urllib.parse import urlparse

from fastapi import HTTPException, Request, status
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from passlib.context import CryptContext

from app.config import get_settings

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

_DUMMY_PASSWORD_HASH = pwd_context.hash("PromptLab-Dummy-Timing-Guard-2026!")

STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

PROGRESSIVE_DELAY_BASE_SECONDS = 0.25
PROGRESSIVE_DELAY_MAX_SECONDS = 2.0


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    if not password or len(password.encode("utf-8")) > 72:
        return False
    try:
        return pwd_context.verify(password, password_hash)
    except ValueError:
        return False


def verify_dummy_password(password: str) -> None:
    verify_password(password, _DUMMY_PASSWORD_HASH)


def validate_password_policy(password: str, email: str | None = None) -> None:
    if not isinstance(password, str) or len(password) < 8:
        raise ValueError("Hasło musi mieć co najmniej 8 znaków.")
    if len(password.encode("utf-8")) > 72:
        raise ValueError("Hasło nie może przekraczać 72 bajtów.")
    if not password.strip():
        raise ValueError("Hasło nie może składać się wyłącznie ze spacji.")
    if any(ch in ("\x00", "\r", "\n") for ch in password):
        raise ValueError("Hasło zawiera niedozwolone znaki sterujące.")
    if not any(ch.islower() for ch in password):
        raise ValueError("Hasło musi zawierać co najmniej jedną małą literę.")
    if not any(ch.isupper() for ch in password):
        raise ValueError("Hasło musi zawierać co najmniej jedną wielką literę.")
    if not any(ch.isdigit() or not ch.isalnum() for ch in password):
        raise ValueError("Hasło musi zawierać co najmniej jedną cyfrę lub znak specjalny.")
    if email and password.strip().lower() == email.strip().lower():
        raise ValueError("Hasło nie może być identyczne z adresem e-mail.")


def _serializer() -> URLSafeTimedSerializer:
    settings = get_settings()
    return URLSafeTimedSerializer(settings.secret_key, salt="promptlab-session")


def create_session_token(user_id: int, session_version: int = 1) -> str:
    return _serializer().dumps({"uid": user_id, "ver": session_version})


def parse_session_token(token: str) -> tuple[int, int] | None:
    settings = get_settings()
    try:
        data = _serializer().loads(token, max_age=settings.session_max_age_seconds)
    except (BadSignature, SignatureExpired):
        return None
    if not isinstance(data, dict):
        return None
    user_id = data.get("uid")
    session_version = data.get("ver", 1)
    if not isinstance(user_id, int) or isinstance(user_id, bool):
        return None
    if not isinstance(session_version, int) or isinstance(session_version, bool) or session_version < 1:
        return None
    return user_id, session_version


def hash_verification_token(raw_token: str) -> str:
    cleaned = raw_token.strip()
    return hashlib.sha256(cleaned.encode("utf-8")).hexdigest()


def generate_verification_token() -> tuple[str, str]:
    raw_token = secrets.token_urlsafe(32)
    return raw_token, hash_verification_token(raw_token)


def compute_progressive_delay(failures: int) -> float:
    """Compute progressive backoff delay in seconds for repeated failed attempts."""
    if failures <= 1:
        return 0.0
    delay = PROGRESSIVE_DELAY_BASE_SECONDS * (2 ** (failures - 2))
    return min(PROGRESSIVE_DELAY_MAX_SECONDS, delay)


def apply_progressive_delay(failures: int) -> float:
    """Sleep for the progressive backoff duration when multiple failures occurred."""
    delay = compute_progressive_delay(failures)
    if delay > 0:
        time.sleep(delay)
    return delay


class RateLimiter:
    """Thread-safe sliding-window rate limiter with periodic cleanup and per-key reset."""

    CLEANUP_EVERY_OPS = 128

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: dict[str, deque[float]] = {}
        self._expirations: dict[str, float] = {}
        self._ops_since_cleanup = 0

    def _cleanup_expired_locked(self, now: float) -> int:
        expired_keys = [
            key
            for key, expires_at in self._expirations.items()
            if expires_at <= now or not self._events.get(key)
        ]
        for key in expired_keys:
            self._events.pop(key, None)
            self._expirations.pop(key, None)
        self._ops_since_cleanup = 0
        return len(expired_keys)

    def _maybe_cleanup_locked(self, now: float) -> None:
        self._ops_since_cleanup += 1
        if self._ops_since_cleanup >= self.CLEANUP_EVERY_OPS:
            self._cleanup_expired_locked(now)

    def cleanup(self) -> int:
        now = time.monotonic()
        with self._lock:
            return self._cleanup_expired_locked(now)

    def is_allowed(self, key: str, max_attempts: int, window_seconds: int) -> tuple[bool, int]:
        """Check whether a key is currently within its rate limit without recording an event."""
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            self._maybe_cleanup_locked(now)
            bucket = self._events.get(key)
            if bucket is None:
                return True, 0
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if not bucket:
                self._events.pop(key, None)
                self._expirations.pop(key, None)
                return True, 0
            if len(bucket) >= max_attempts:
                retry_after = max(1, math.ceil(bucket[0] + window_seconds - now))
                return False, retry_after
            return True, 0

    def record(self, key: str, window_seconds: int) -> int:
        """Record an event for `key` and return the current event count inside the window."""
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            self._maybe_cleanup_locked(now)
            bucket = self._events.get(key)
            if bucket is None:
                bucket = deque()
                self._events[key] = bucket
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            bucket.append(now)
            self._expirations[key] = max(self._expirations.get(key, 0.0), now + window_seconds)
            return len(bucket)

    def check_and_record(self, key: str, max_attempts: int, window_seconds: int) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            self._maybe_cleanup_locked(now)
            bucket = self._events.get(key)
            if bucket is None:
                bucket = deque()
                self._events[key] = bucket
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= max_attempts:
                retry_after = max(1, math.ceil(bucket[0] + window_seconds - now))
                return False, retry_after
            bucket.append(now)
            self._expirations[key] = max(self._expirations.get(key, 0.0), now + window_seconds)
            return True, 0

    def clear_key(self, key: str) -> None:
        """Clear recorded events for a single key (e.g. after successful authentication)."""
        with self._lock:
            self._events.pop(key, None)
            self._expirations.pop(key, None)

    def reset(self) -> None:
        with self._lock:
            self._events.clear()
            self._expirations.clear()
            self._ops_since_cleanup = 0


rate_limiter = RateLimiter()


def enforce_rate_limit(key: str, max_attempts: int, window_seconds: int, detail: str) -> None:
    allowed, retry_after = rate_limiter.check_and_record(
        key=key,
        max_attempts=max_attempts,
        window_seconds=window_seconds,
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"{detail} Spróbuj ponownie za {retry_after} s.",
            headers={"Retry-After": str(retry_after)},
        )


def check_rate_limit(key: str, max_attempts: int, window_seconds: int, detail: str) -> None:
    allowed, retry_after = rate_limiter.is_allowed(
        key=key,
        max_attempts=max_attempts,
        window_seconds=window_seconds,
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"{detail} Spróbuj ponownie za {retry_after} s.",
            headers={"Retry-After": str(retry_after)},
        )


def record_rate_limit_hit(key: str, window_seconds: int) -> int:
    return rate_limiter.record(key=key, window_seconds=window_seconds)


def reset_rate_limit(key: str) -> None:
    rate_limiter.clear_key(key)


_INTERNAL_PROXY_NETWORKS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("::/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)


def _get_header_ci(headers: Mapping[str, str] | None, name: str) -> str | None:
    if not headers:
        return None
    target = name.lower()
    for key, value in headers.items():
        if key.lower() == target:
            return value
    return None


def _is_internal_proxy_ip(ip_str: str) -> bool:
    parsed = ipaddress.ip_address(ip_str)
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        parsed = parsed.ipv4_mapped
    return any(parsed in net for net in _INTERNAL_PROXY_NETWORKS)


def _parse_valid_ip(raw_value: str | None) -> str | None:
    if not raw_value:
        return None
    candidate = raw_value.strip().strip('"').strip("'")
    if not candidate:
        return None

    if candidate.lower().startswith("for="):
        candidate = candidate[4:].strip().strip('"').strip("'")

    # Handle bracketed IPv6 with optional port: [2001:db8::1]:443
    if candidate.startswith("["):
        end_bracket = candidate.find("]")
        if end_bracket == -1:
            return None
        rest = candidate[end_bracket + 1 :]
        if rest and not (rest.startswith(":") and rest[1:].isdigit()):
            return None
        candidate = candidate[1:end_bracket]
    # Handle IPv4 with port: 203.0.113.195:54321
    elif candidate.count(":") == 1 and "." in candidate:
        host_part, port_part = candidate.rsplit(":", 1)
        if not port_part.isdigit():
            return None
        candidate = host_part

    if "%" in candidate:
        candidate = candidate.split("%", 1)[0]

    try:
        parsed = ipaddress.ip_address(candidate)
    except ValueError:
        return None

    if parsed.is_unspecified:
        return None
    return str(parsed)


def get_client_ip(request: Request) -> str:
    settings = get_settings()
    raw_peer = request.client.host if request.client and request.client.host else None
    parsed_client = _parse_valid_ip(raw_peer)

    trust_forwarded = (
        settings.trust_proxy_headers
        or parsed_client is None
        or _is_internal_proxy_ip(parsed_client)
    )

    if trust_forwarded:
        forwarded_for = _get_header_ci(request.headers, "x-forwarded-for")
        if forwarded_for:
            valid_ips = [
                parsed
                for part in forwarded_for.split(",")
                if (parsed := _parse_valid_ip(part)) is not None
            ]
            if valid_ips:
                for ip_str in reversed(valid_ips):
                    if not _is_internal_proxy_ip(ip_str):
                        return ip_str
                return valid_ips[0]

        real_ip = _parse_valid_ip(_get_header_ci(request.headers, "x-real-ip"))
        if real_ip:
            return real_ip

    if parsed_client:
        return parsed_client
    if raw_peer and raw_peer.strip():
        return raw_peer.strip()

    return "unknown"


def _allowed_origins(request: Request) -> set[str]:
    settings = get_settings()
    allowed = {o.rstrip("/") for o in settings.cors_origin_list}
    allowed.add(settings.normalized_app_base_url)
    request_origin = f"{request.url.scheme}://{request.url.netloc}".rstrip("/")
    allowed.add(request_origin)
    return allowed


def verify_csrf_and_origin(request: Request) -> None:
    if request.method.upper() not in STATE_CHANGING_METHODS:
        return

    origin = request.headers.get("origin")
    if origin:
        parsed = urlparse(origin)
        normalized_origin = f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
        if normalized_origin not in _allowed_origins(request):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Nie można przetworzyć żądania z tego adresu. Odśwież stronę i spróbuj ponownie.",
            )

    settings = get_settings()
    has_session_cookie = bool(request.cookies.get(settings.session_cookie_name))
    is_auth_mutation = request.url.path.startswith("/api/auth/")

    if has_session_cookie or is_auth_mutation:
        requested_with = (request.headers.get("x-requested-with") or "").strip()
        if requested_with != "XMLHttpRequest":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Nie można zweryfikować bezpieczeństwa żądania. Odśwież stronę i spróbuj ponownie.",
            )