from __future__ import annotations

import hashlib
import math
import secrets
import threading
import time
from collections import deque
from urllib.parse import urlparse

from fastapi import HTTPException, Request, status
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from passlib.context import CryptContext

from app.config import get_settings

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

_DUMMY_PASSWORD_HASH = pwd_context.hash("PromptLab-Dummy-Timing-Guard-2026!")

STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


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


class RateLimiter:
    """Thread-safe sliding-window rate limiter keyed by scope and identifier."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: dict[str, deque[float]] = {}

    def check_and_record(self, key: str, max_attempts: int, window_seconds: int) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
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
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._events.clear()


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


def get_client_ip(request: Request) -> str:
    if request.client and request.client.host:
        return request.client.host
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
                detail="Żądanie odrzucone przez ochronę CSRF (niezaufane źródło Origin).",
            )

    settings = get_settings()
    has_session_cookie = bool(request.cookies.get(settings.session_cookie_name))
    is_auth_mutation = request.url.path.startswith("/api/auth/")

    if has_session_cookie or is_auth_mutation:
        requested_with = (request.headers.get("x-requested-with") or "").strip()
        if requested_with != "XMLHttpRequest":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Brak wymaganego nagłówka bezpieczeństwa żądania (CSRF).",
            )