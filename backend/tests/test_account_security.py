from __future__ import annotations

from datetime import timedelta
import os
from types import SimpleNamespace
from unittest.mock import patch

os.environ["DATABASE_URL"] = "sqlite:///./test_promptlab.db"
os.environ["SECRET_KEY"] = "test-secret-key-account-security"
os.environ["GEMINI_API_KEY"] = ""

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

from app.config import get_settings
from app.database import Base, SessionLocal, engine, init_db, utc_now
from app.models import (
    EmailVerificationToken,
    Experiment,
    ExperimentVersion,
    PasswordResetToken,
    PromptSession,
    PromptVariant,
    User,
)
from app.security import (
    PROGRESSIVE_DELAY_MAX_SECONDS,
    RateLimiter,
    compute_progressive_delay,
    get_client_ip,
    hash_verification_token,
    rate_limiter,
)
from app.services.email import EmailDeliveryError

CSRF_HEADERS = {"X-Requested-With": "XMLHttpRequest"}


def _reset_state() -> None:
    Base.metadata.drop_all(bind=engine)
    init_db()
    rate_limiter.reset()
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SMTP_HOST", "")
    monkeypatch.setenv("SMTP_FROM_EMAIL", "")
    monkeypatch.setenv("EMAIL_VERIFICATION_RESEND_COOLDOWN_SECONDS", "60")
    monkeypatch.setenv("PASSWORD_RESET_RESEND_COOLDOWN_SECONDS", "60")
    monkeypatch.setenv("TRUST_PROXY_HEADERS", "true")
    _reset_state()
    yield
    get_settings.cache_clear()


def _new_client() -> TestClient:
    from app.main import app

    return TestClient(app, headers=CSRF_HEADERS)


def _register_user(
    client: TestClient,
    email: str,
    password: str = "StrongPass1!",
    display_name: str = "Tester",
) -> dict:
    res = client.post(
        "/api/auth/register",
        json={"email": email, "password": password, "display_name": display_name},
    )
    assert res.status_code == 201, res.text
    return res.json()


# ==============================================================================
# 1. TESTY BEZPIECZNEJ ZMIANY HASŁA
# ==============================================================================


def test_change_password_success_updates_hash_and_timestamp() -> None:
    client = _new_client()
    _register_user(client, "user@example.com", "OldPass123!")

    with SessionLocal() as db:
        user_before = db.scalar(select(User).where(User.email == "user@example.com"))
        assert user_before is not None
        old_hash = user_before.password_hash
        assert user_before.password_changed_at is None
        assert old_hash != "OldPass123!"
        assert old_hash.startswith("$2")

    res = client.post(
        "/api/auth/change-password",
        json={
            "current_password": "OldPass123!",
            "new_password": "NewStrongPass456!",
            "confirm_password": "NewStrongPass456!",
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["user"]["password_changed_at"] is not None

    with SessionLocal() as db:
        user_after = db.scalar(select(User).where(User.email == "user@example.com"))
        assert user_after is not None
        assert user_after.password_hash != old_hash
        assert user_after.password_hash != "NewStrongPass456!"
        assert user_after.password_hash.startswith("$2")
        assert user_after.password_changed_at is not None

    # Old password no longer works
    client.post("/api/auth/logout")
    bad_login = client.post(
        "/api/auth/login",
        json={"email": "user@example.com", "password": "OldPass123!"},
    )
    assert bad_login.status_code == 401

    # New password works
    good_login = client.post(
        "/api/auth/login",
        json={"email": "user@example.com", "password": "NewStrongPass456!"},
    )
    assert good_login.status_code == 200


def test_change_password_rejects_wrong_current_password() -> None:
    client = _new_client()
    _register_user(client, "user@example.com", "OldPass123!")

    res = client.post(
        "/api/auth/change-password",
        json={
            "current_password": "WrongPassword99!",
            "new_password": "NewStrongPass456!",
            "confirm_password": "NewStrongPass456!",
        },
    )
    assert res.status_code == 400
    assert "nieprawidłowe" in res.json()["detail"].lower()

    # Original password still valid
    client.post("/api/auth/logout")
    login = client.post(
        "/api/auth/login",
        json={"email": "user@example.com", "password": "OldPass123!"},
    )
    assert login.status_code == 200


def test_change_password_requires_authentication() -> None:
    client = _new_client()
    res = client.post(
        "/api/auth/change-password",
        json={
            "current_password": "OldPass123!",
            "new_password": "NewStrongPass456!",
            "confirm_password": "NewStrongPass456!",
        },
    )
    assert res.status_code == 401


def test_change_password_cannot_affect_another_user() -> None:
    victim_client = _new_client()
    victim = _register_user(victim_client, "victim@example.com", "VictimPass123!")

    attacker_client = _new_client()
    _register_user(attacker_client, "attacker@example.com", "AttackerPass123!")

    # Attacker tries to pass victim's id/email in payload
    res = attacker_client.post(
        "/api/auth/change-password",
        json={
            "user_id": victim["id"],
            "email": "victim@example.com",
            "current_password": "AttackerPass123!",
            "new_password": "AttackerNewPass456!",
            "confirm_password": "AttackerNewPass456!",
        },
    )
    assert res.status_code == 200
    assert res.json()["user"]["email"] == "attacker@example.com"

    # Victim's original password is completely untouched
    victim_check = _new_client()
    login_victim = victim_check.post(
        "/api/auth/login",
        json={"email": "victim@example.com", "password": "VictimPass123!"},
    )
    assert login_victim.status_code == 200


@pytest.mark.parametrize(
    ("current_pwd", "new_pwd", "confirm_pwd"),
    [
        ("OldPass123!", "short1A", "short1A"),  # < 8 chars
        ("OldPass123!", "alllowercase1!", "alllowercase1!"),  # no uppercase
        ("OldPass123!", "ALLUPPERCASE1!", "ALLUPPERCASE1!"),  # no lowercase
        ("OldPass123!", "NoDigitsOrSymbols", "NoDigitsOrSymbols"),  # no digit or symbol
        ("OldPass123!", "        ", "        "),  # whitespace only
        ("OldPass123!", "NewPass123!", "DifferentPass123!"),  # mismatch confirmation
        ("OldPass123!", "OldPass123!", "OldPass123!"),  # same as current
        ("OldPass123!", "A" * 70 + "b1!", "A" * 70 + "b1!"),  # > 72 bytes
        ("OldPass123!", "User@example.com1", "User@example.com1"),  # valid distinct
    ],
)
def test_change_password_policy_and_format_validation(current_pwd: str, new_pwd: str, confirm_pwd: str) -> None:
    client = _new_client()
    _register_user(client, "user@example.com", "OldPass123!")

    res = client.post(
        "/api/auth/change-password",
        json={
            "current_password": current_pwd,
            "new_password": new_pwd,
            "confirm_password": confirm_pwd,
        },
    )
    if new_pwd == "User@example.com1":
        assert res.status_code == 200
    else:
        assert res.status_code == 422


def test_change_password_rejects_email_as_password() -> None:
    client = _new_client()
    _register_user(client, "User1@Example.com", "OldPass123!")

    res = client.post(
        "/api/auth/change-password",
        json={
            "current_password": "OldPass123!",
            "new_password": "User1@Example.com",
            "confirm_password": "User1@Example.com",
        },
    )
    assert res.status_code == 422


def test_change_password_invalidates_other_sessions_but_keeps_current() -> None:
    session_a = _new_client()
    _register_user(session_a, "multi@example.com", "InitialPass1!")

    session_b = _new_client()
    login_b = session_b.post(
        "/api/auth/login",
        json={"email": "multi@example.com", "password": "InitialPass1!"},
    )
    assert login_b.status_code == 200
    assert session_b.get("/api/auth/me").status_code == 200

    # Session A changes password
    change_res = session_a.post(
        "/api/auth/change-password",
        json={
            "current_password": "InitialPass1!",
            "new_password": "RotatedPass2!",
            "confirm_password": "RotatedPass2!",
        },
    )
    assert change_res.status_code == 200

    # Session A remains valid
    assert session_a.get("/api/auth/me").status_code == 200

    # Session B is immediately invalidated
    assert session_b.get("/api/auth/me").status_code == 401
    assert session_b.get("/api/history").status_code == 401


def test_csrf_protection_blocks_missing_header_and_untrusted_origin() -> None:
    from app.main import app

    client = _new_client()
    _register_user(client, "csrf@example.com", "InitialPass1!")
    cookie_val = client.cookies.get("promptlab_session")
    assert cookie_val

    raw_client = TestClient(app)
    raw_client.cookies.set("promptlab_session", cookie_val)

    no_header = raw_client.post(
        "/api/auth/change-password",
        json={
            "current_password": "InitialPass1!",
            "new_password": "RotatedPass2!",
            "confirm_password": "RotatedPass2!",
        },
    )
    assert no_header.status_code == 403

    bad_origin = raw_client.post(
        "/api/auth/change-password",
        headers={"X-Requested-With": "XMLHttpRequest", "Origin": "https://evil.example.org"},
        json={
            "current_password": "InitialPass1!",
            "new_password": "RotatedPass2!",
            "confirm_password": "RotatedPass2!",
        },
    )
    assert bad_origin.status_code == 403


def test_change_password_rate_limiting() -> None:
    client = _new_client()
    _register_user(client, "ratelimit@example.com", "InitialPass1!")

    for _ in range(5):
        res = client.post(
            "/api/auth/change-password",
            json={
                "current_password": "WrongPassword1!",
                "new_password": "RotatedPass2!",
                "confirm_password": "RotatedPass2!",
            },
        )
        assert res.status_code == 400

    blocked = client.post(
        "/api/auth/change-password",
        json={
            "current_password": "InitialPass1!",
            "new_password": "RotatedPass2!",
            "confirm_password": "RotatedPass2!",
        },
    )
    assert blocked.status_code == 429
    assert "Retry-After" in blocked.headers


# ==============================================================================
# 2. TESTY LIMITERA LOGOWANIA, NAGŁÓWKÓW PROXY I RESETU PO SUKCESIE
# ==============================================================================


def test_successful_logins_do_not_trigger_rate_limit() -> None:
    client = _new_client()
    _register_user(client, "legit@example.com", "StrongPass1!")
    client.post("/api/auth/logout")

    # Even 25 consecutive successful logins never lock out the legitimate user
    for _ in range(25):
        login_res = client.post(
            "/api/auth/login",
            json={"email": "legit@example.com", "password": "StrongPass1!"},
        )
        assert login_res.status_code == 200
        client.post("/api/auth/logout")


def test_successful_login_resets_failed_attempt_counter() -> None:
    client = _new_client()
    _register_user(client, "resetcounter@example.com", "StrongPass1!")
    client.post("/api/auth/logout")

    with patch("app.routers.auth.apply_progressive_delay"):
        # 6 failed attempts (below the 8-attempt per-IP-account limit)
        for _ in range(6):
            fail = client.post(
                "/api/auth/login",
                json={"email": "resetcounter@example.com", "password": "WrongPassword1!"},
            )
            assert fail.status_code == 401

        # Legitimate login succeeds and resets the account failure counters
        ok = client.post(
            "/api/auth/login",
            json={"email": "resetcounter@example.com", "password": "StrongPass1!"},
        )
        assert ok.status_code == 200
        client.post("/api/auth/logout")

        # Another 6 failed attempts are allowed because the counter was reset on success
        for _ in range(6):
            fail_again = client.post(
                "/api/auth/login",
                json={"email": "resetcounter@example.com", "password": "WrongPassword1!"},
            )
            assert fail_again.status_code == 401


def test_login_rate_limit_blocks_after_8_failed_attempts_and_supports_proxy_headers() -> None:
    client = _new_client()
    _register_user(client, "proxyuser@example.com", "StrongPass1!")
    client.post("/api/auth/logout")

    with patch("app.routers.auth.apply_progressive_delay"):
        # Attacker behind load balancer (10.0.0.5) with client IP 198.51.100.10 fails 8 times
        for _ in range(8):
            res = client.post(
                "/api/auth/login",
                headers={"X-Forwarded-For": "198.51.100.10, 10.0.0.5"},
                json={"email": "proxyuser@example.com", "password": "WrongPassword1!"},
            )
            assert res.status_code == 401

        # 9th attempt from 198.51.100.10 is blocked with 429
        blocked = client.post(
            "/api/auth/login",
            headers={"X-Forwarded-For": "198.51.100.10, 10.0.0.5"},
            json={"email": "proxyuser@example.com", "password": "StrongPass1!"},
        )
        assert blocked.status_code == 429
        assert "Retry-After" in blocked.headers

        # Another legitimate client behind the same load balancer (198.51.100.20) is NOT blocked
        other_client_login = client.post(
            "/api/auth/login",
            headers={"X-Forwarded-For": "198.51.100.20, 10.0.0.5"},
            json={"email": "proxyuser@example.com", "password": "StrongPass1!"},
        )
        assert other_client_login.status_code == 200


def test_login_aggregate_account_rate_limit_protects_against_distributed_attacks() -> None:
    client = _new_client()
    _register_user(client, "target@example.com", "StrongPass1!")
    _register_user(client, "bystander@example.com", "StrongPass1!")
    client.post("/api/auth/logout")

    with patch("app.routers.auth.apply_progressive_delay"):
        # 15 failed attempts spread across 15 distinct client IPs (1 per IP)
        for idx in range(15):
            res = client.post(
                "/api/auth/login",
                headers={"X-Forwarded-For": f"203.0.113.{idx + 1}"},
                json={"email": "target@example.com", "password": "WrongPassword1!"},
            )
            assert res.status_code == 401

        # 16th attempt from a brand-new IP is blocked by the aggregate per-account limit
        blocked = client.post(
            "/api/auth/login",
            headers={"X-Forwarded-For": "203.0.113.250"},
            json={"email": "target@example.com", "password": "StrongPass1!"},
        )
        assert blocked.status_code == 429

        # Other accounts remain completely unaffected
        bystander_ok = client.post(
            "/api/auth/login",
            headers={"X-Forwarded-For": "203.0.113.250"},
            json={"email": "bystander@example.com", "password": "StrongPass1!"},
        )
        assert bystander_ok.status_code == 200


def test_get_client_ip_parses_proxy_headers_and_ipv6_ports() -> None:
    req_xff = SimpleNamespace(
        headers={"x-forwarded-for": "10.0.0.1, 198.51.100.42:54321, 172.16.0.2"},
        client=SimpleNamespace(host="10.0.0.1"),
    )
    assert get_client_ip(req_xff) == "198.51.100.42"  # type: ignore[arg-type]

    req_ipv6 = SimpleNamespace(
        headers={"x-real-ip": "[2001:db8::1]:443"},
        client=SimpleNamespace(host="127.0.0.1"),
    )
    assert get_client_ip(req_ipv6) == "2001:db8::1"  # type: ignore[arg-type]

    req_invalid = SimpleNamespace(
        headers={"x-forwarded-for": "not-an-ip, 0.0.0.0"},
        client=SimpleNamespace(host="127.0.0.1"),
    )
    assert get_client_ip(req_invalid) == "127.0.0.1"  # type: ignore[arg-type]


def test_rate_limiter_cleanup_and_progressive_delay() -> None:
    limiter = RateLimiter()
    limiter.record("expired-key", window_seconds=0)
    assert "expired-key" in limiter._events
    removed = limiter.cleanup()
    assert removed == 1
    assert "expired-key" not in limiter._events

    assert compute_progressive_delay(0) == 0.0
    assert compute_progressive_delay(1) == 0.0
    assert compute_progressive_delay(2) == 0.25
    assert compute_progressive_delay(3) == 0.5
    assert compute_progressive_delay(10) == PROGRESSIVE_DELAY_MAX_SECONDS


# ==============================================================================
# 3. TESTY RESETOWANIA HASŁA (FORGOT PASSWORD & RESET PASSWORD)
# ==============================================================================


def test_password_reset_full_flow_invalidates_sessions_and_updates_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_FROM_EMAIL", "noreply@promptlab.test")
    get_settings.cache_clear()

    active_session = _new_client()
    with patch("app.routers.auth.send_verification_email"):
        _register_user(active_session, "resetme@example.com", "OldPass123!", "Reset User")

    assert active_session.get("/api/auth/me").status_code == 200

    reset_payloads: list[dict] = []
    anon_client = _new_client()
    with patch("app.routers.auth.send_password_reset_email", side_effect=lambda **kw: reset_payloads.append(kw)):
        forgot_res = anon_client.post(
            "/api/auth/forgot-password",
            json={"email": "resetme@example.com"},
        )
    assert forgot_res.status_code == 200
    assert len(reset_payloads) == 1
    raw_token = reset_payloads[0]["raw_token"]
    assert len(raw_token) >= 32

    # Ensure only SHA-256 hash is stored in password_reset_tokens
    with SessionLocal() as db:
        token_row = db.scalar(select(PasswordResetToken))
        assert token_row is not None
        assert token_row.token_hash != raw_token
        assert token_row.token_hash == hash_verification_token(raw_token)
        assert token_row.used is False
        assert token_row.used_at is None

    # Complete password reset
    reset_res = anon_client.post(
        "/api/auth/reset-password",
        json={
            "token": raw_token,
            "new_password": "BrandNewPass99!",
            "confirm_password": "BrandNewPass99!",
        },
    )
    assert reset_res.status_code == 200

    # Token is marked as used and cannot be replayed
    with SessionLocal() as db:
        token_after = db.scalar(select(PasswordResetToken))
        assert token_after is not None
        assert token_after.used is True
        assert token_after.used_at is not None

    replay = anon_client.post(
        "/api/auth/reset-password",
        json={
            "token": raw_token,
            "new_password": "AnotherPass88!",
            "confirm_password": "AnotherPass88!",
        },
    )
    assert replay.status_code == 400
    assert "wykorzystany" in replay.json()["detail"].lower()

    # Existing active session was invalidated via session_version bump
    assert active_session.get("/api/auth/me").status_code == 401

    # Old password no longer works
    old_login = anon_client.post(
        "/api/auth/login",
        json={"email": "resetme@example.com", "password": "OldPass123!"},
    )
    assert old_login.status_code == 401

    # New password works
    new_login = anon_client.post(
        "/api/auth/login",
        json={"email": "resetme@example.com", "password": "BrandNewPass99!"},
    )
    assert new_login.status_code == 200
    assert anon_client.get("/api/auth/me").json()["password_changed_at"] is not None


def test_password_reset_rejects_expired_revoked_and_weak_passwords(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_FROM_EMAIL", "noreply@promptlab.test")
    monkeypatch.setenv("PASSWORD_RESET_RESEND_COOLDOWN_SECONDS", "0")
    get_settings.cache_clear()

    client = _new_client()
    with patch("app.routers.auth.send_verification_email"):
        _register_user(client, "tokens@example.com", "OldPass123!")
    client.post("/api/auth/logout")

    sent: list[dict] = []
    with patch("app.routers.auth.send_password_reset_email", side_effect=lambda **kw: sent.append(kw)):
        assert client.post("/api/auth/forgot-password", json={"email": "tokens@example.com"}).status_code == 200
        first_token = sent[0]["raw_token"]

        # Weak password or password matching email fails with 422 WITHOUT burning the valid token
        weak_res = client.post(
            "/api/auth/reset-password",
            json={
                "token": first_token,
                "new_password": "weak",
                "confirm_password": "weak",
            },
        )
        assert weak_res.status_code == 422

        email_pwd_res = client.post(
            "/api/auth/reset-password",
            json={
                "token": first_token,
                "new_password": "Tokens@example.com",
                "confirm_password": "Tokens@example.com",
            },
        )
        assert email_pwd_res.status_code == 422

        # Issuing a second reset token revokes the first one
        assert client.post("/api/auth/forgot-password", json={"email": "tokens@example.com"}).status_code == 200
        second_token = sent[1]["raw_token"]

    revoked_res = client.post(
        "/api/auth/reset-password",
        json={
            "token": first_token,
            "new_password": "ValidNewPass1!",
            "confirm_password": "ValidNewPass1!",
        },
    )
    assert revoked_res.status_code == 400
    assert "unieważniony" in revoked_res.json()["detail"].lower()

    # Expire the second token in DB
    with SessionLocal() as db:
        row = db.scalar(
            select(PasswordResetToken).where(PasswordResetToken.token_hash == hash_verification_token(second_token))
        )
        assert row is not None
        row.expires_at = utc_now() - timedelta(minutes=1)
        db.commit()

    expired_res = client.post(
        "/api/auth/reset-password",
        json={
            "token": second_token,
            "new_password": "ValidNewPass1!",
            "confirm_password": "ValidNewPass1!",
        },
    )
    assert expired_res.status_code == 400
    assert "wygasł" in expired_res.json()["detail"].lower()


def test_forgot_password_prevents_account_enumeration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_FROM_EMAIL", "noreply@promptlab.test")
    get_settings.cache_clear()

    client = _new_client()
    with patch("app.routers.auth.send_verification_email"):
        _register_user(client, "known@example.com", "StrongPass1!")
    client.post("/api/auth/logout")

    with patch("app.routers.auth.send_password_reset_email"):
        res_known = client.post("/api/auth/forgot-password", json={"email": "known@example.com"})
        res_unknown = client.post("/api/auth/forgot-password", json={"email": "unknown@example.com"})

    assert res_known.status_code == 200
    assert res_unknown.status_code == 200
    assert res_known.json()["message"] == res_unknown.json()["message"]


# ==============================================================================
# 4. TESTY WERYFIKACJI ADRESU E-MAIL
# ==============================================================================


def test_email_verification_full_flow_and_hashed_storage(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_FROM_EMAIL", "noreply@promptlab.test")
    get_settings.cache_clear()

    sent_payloads: list[dict] = []

    def fake_send(**kwargs):
        sent_payloads.append(kwargs)

    client = _new_client()
    with patch("app.routers.auth.send_verification_email", side_effect=fake_send):
        created = _register_user(client, "verify@example.com", "StrongPass1!", "Weryfikacja")

    assert created["email_verified"] is False
    assert created["email_verified_at"] is None
    assert len(sent_payloads) == 1
    raw_token = sent_payloads[0]["raw_token"]
    assert len(raw_token) >= 32

    # Ensure raw token is NOT stored in database; only SHA-256 hash is persisted
    with SessionLocal() as db:
        token_rows = db.scalars(select(EmailVerificationToken)).all()
        assert len(token_rows) == 1
        row = token_rows[0]
        assert row.token_hash != raw_token
        assert row.token_hash == hash_verification_token(raw_token)
        assert row.used_at is None
        assert row.revoked_at is None

    # Verify token via POST endpoint
    verify_res = client.post("/api/auth/verify-email", json={"token": raw_token})
    assert verify_res.status_code == 200
    verify_body = verify_res.json()
    assert verify_body["email_verified"] is True
    assert verify_body["email_verified_at"] is not None

    # Confirm user state in /me
    me = client.get("/api/auth/me").json()
    assert me["email_verified"] is True
    assert me["email_verified_at"] is not None

    # Replay attempt with already used token fails
    replay = client.post("/api/auth/verify-email", json={"token": raw_token})
    assert replay.status_code == 400
    assert "wykorzystany" in replay.json()["detail"].lower()


def test_email_verification_rejects_invalid_and_expired_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_FROM_EMAIL", "noreply@promptlab.test")
    get_settings.cache_clear()

    sent_payloads: list[dict] = []
    client = _new_client()
    with patch("app.routers.auth.send_verification_email", side_effect=lambda **kw: sent_payloads.append(kw)):
        _register_user(client, "expired@example.com", "StrongPass1!")

    raw_token = sent_payloads[0]["raw_token"]

    # Invalid token
    invalid_res = client.post("/api/auth/verify-email", json={"token": "nonexistent_token_value_1234567890"})
    assert invalid_res.status_code == 400

    # Expire token in DB
    with SessionLocal() as db:
        row = db.scalar(select(EmailVerificationToken))
        assert row is not None
        row.expires_at = utc_now() - timedelta(minutes=1)
        db.commit()

    expired_res = client.post("/api/auth/verify-email", json={"token": raw_token})
    assert expired_res.status_code == 400
    assert "wygasł" in expired_res.json()["detail"].lower()

    assert client.get("/api/auth/me").json()["email_verified"] is False


def test_email_verification_detects_account_email_inconsistency(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_FROM_EMAIL", "noreply@promptlab.test")
    get_settings.cache_clear()

    sent_payloads: list[dict] = []
    client = _new_client()
    with patch("app.routers.auth.send_verification_email", side_effect=lambda **kw: sent_payloads.append(kw)):
        _register_user(client, "orig@example.com", "StrongPass1!")

    raw_token = sent_payloads[0]["raw_token"]

    # Simulate email inconsistency between token target email and user's current email
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == "orig@example.com"))
        assert user is not None
        user.email = "changed@example.com"
        db.commit()

    mismatch_res = client.post("/api/auth/verify-email", json={"token": raw_token})
    assert mismatch_res.status_code == 400
    assert "niezgodności" in mismatch_res.json()["detail"].lower()

    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == "changed@example.com"))
        assert user is not None
        assert user.email_verified is False


def test_resend_verification_revokes_previous_token_and_enforces_cooldown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_FROM_EMAIL", "noreply@promptlab.test")
    monkeypatch.setenv("EMAIL_VERIFICATION_RESEND_COOLDOWN_SECONDS", "60")
    get_settings.cache_clear()

    sent_payloads: list[dict] = []
    client = _new_client()
    with patch("app.routers.auth.send_verification_email", side_effect=lambda **kw: sent_payloads.append(kw)):
        _register_user(client, "resend@example.com", "StrongPass1!")
        first_token = sent_payloads[0]["raw_token"]

        # Immediate resend blocked by cooldown
        too_soon = client.post("/api/auth/resend-verification", json={})
        assert too_soon.status_code == 429

        # Age the first token beyond cooldown window
        with SessionLocal() as db:
            first_row = db.scalar(select(EmailVerificationToken))
            assert first_row is not None
            first_row.created_at = utc_now() - timedelta(seconds=120)
            db.commit()

        resend_ok = client.post("/api/auth/resend-verification", json={})
        assert resend_ok.status_code == 200
        assert resend_ok.json()["sent"] is True
        second_token = sent_payloads[1]["raw_token"]
        assert second_token != first_token

    # Old token is revoked and cannot be used
    old_verify = client.post("/api/auth/verify-email", json={"token": first_token})
    assert old_verify.status_code == 400
    assert "unieważniony" in old_verify.json()["detail"].lower()

    # New token succeeds
    new_verify = client.post("/api/auth/verify-email", json={"token": second_token})
    assert new_verify.status_code == 200
    assert new_verify.json()["email_verified"] is True

    # Resending after verification reports already_verified=True
    after_verified = client.post("/api/auth/resend-verification", json={})
    assert after_verified.status_code == 200
    assert after_verified.json()["already_verified"] is True
    assert after_verified.json()["sent"] is False


def test_resend_verification_smtp_failure_rolls_back_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_FROM_EMAIL", "noreply@promptlab.test")
    monkeypatch.setenv("EMAIL_VERIFICATION_RESEND_COOLDOWN_SECONDS", "0")
    get_settings.cache_clear()

    sent_payloads: list[dict] = []
    client = _new_client()
    with patch("app.routers.auth.send_verification_email", side_effect=lambda **kw: sent_payloads.append(kw)):
        _register_user(client, "smtpfail@example.com", "StrongPass1!")

    first_token = sent_payloads[0]["raw_token"]

    with patch("app.routers.auth.send_verification_email", side_effect=EmailDeliveryError("SMTP down")):
        fail_res = client.post("/api/auth/resend-verification", json={})
        assert fail_res.status_code == 503

    # Because of rollback on SMTP failure, the initial token remains valid and usable
    verify_res = client.post("/api/auth/verify-email", json={"token": first_token})
    assert verify_res.status_code == 200
    assert verify_res.json()["email_verified"] is True


def test_unauthenticated_resend_prevents_account_enumeration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_FROM_EMAIL", "noreply@promptlab.test")
    get_settings.cache_clear()

    client = _new_client()
    with patch("app.routers.auth.send_verification_email"):
        _register_user(client, "exists@example.com", "StrongPass1!")
    client.post("/api/auth/logout")

    with patch("app.routers.auth.send_verification_email"):
        res_existing = client.post("/api/auth/resend-verification", json={"email": "exists@example.com"})
        res_unknown = client.post("/api/auth/resend-verification", json={"email": "nobody@example.com"})

    assert res_existing.status_code == 200
    assert res_unknown.status_code == 200
    assert res_existing.json()["message"] == res_unknown.json()["message"]


def test_concurrent_verification_race_condition_allows_single_claim(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_FROM_EMAIL", "noreply@promptlab.test")
    get_settings.cache_clear()

    sent_payloads: list[dict] = []
    client_1 = _new_client()
    client_2 = _new_client()
    with patch("app.routers.auth.send_verification_email", side_effect=lambda **kw: sent_payloads.append(kw)):
        _register_user(client_1, "race@example.com", "StrongPass1!")

    raw_token = sent_payloads[0]["raw_token"]
    r1 = client_1.post("/api/auth/verify-email", json={"token": raw_token})
    r2 = client_2.post("/api/auth/verify-email", json={"token": raw_token})

    statuses = sorted([r1.status_code, r2.status_code])
    assert statuses == [200, 400]


# ==============================================================================
# 5. TESTY USUWANIA KONTA
# ==============================================================================


def test_delete_account_removes_owned_data_and_clears_session_cookie() -> None:
    client = _new_client()
    user = _register_user(client, "delete@example.com")
    user_id = user["id"]

    with SessionLocal() as db:
        prompt_session = PromptSession(
            user_id=user_id,
            title="Zapisany prompt",
            original_prompt="Napisz raport",
        )
        prompt_session.variants.append(
            PromptVariant(
                name="Wariant",
                style="krotki",
                explanation="Wariant testowy",
                content="Napisz krótki raport",
            )
        )
        experiment = Experiment(
            user_id=user_id,
            title="Eksperyment",
            criteria_json='["jasność"]',
        )
        experiment.versions.append(ExperimentVersion(label="V1", content="Prompt testowy"))
        db.add_all(
            [
                prompt_session,
                experiment,
                EmailVerificationToken(
                    user_id=user_id,
                    email="delete@example.com",
                    token_hash="a" * 64,
                    expires_at=utc_now() + timedelta(days=1),
                ),
                PasswordResetToken(
                    user_id=user_id,
                    email="delete@example.com",
                    token_hash="b" * 64,
                    expires_at=utc_now() + timedelta(hours=1),
                ),
            ]
        )
        db.commit()
        prompt_session_id = prompt_session.id
        experiment_id = experiment.id

    response = client.request(
        "DELETE",
        "/api/auth/account",
        json={"current_password": "StrongPass1!"},
    )

    assert response.status_code == 200
    assert response.json()["message"] == "Konto i powiązane dane zostały trwale usunięte."
    cookie_header = response.headers["set-cookie"]
    assert f"{get_settings().session_cookie_name}=" in cookie_header
    assert "Max-Age=0" in cookie_header
    assert client.get("/api/auth/session").json() == {"authenticated": False, "user": None}

    with SessionLocal() as db:
        assert db.get(User, user_id) is None
        assert db.get(PromptSession, prompt_session_id) is None
        assert db.scalar(select(PromptVariant.id).where(PromptVariant.session_id == prompt_session_id)) is None
        assert db.scalar(
            select(EmailVerificationToken.id).where(EmailVerificationToken.user_id == user_id)
        ) is None
        assert db.scalar(
            select(PasswordResetToken.id).where(PasswordResetToken.user_id == user_id)
        ) is None
        assert db.get(Experiment, experiment_id) is None
        assert db.scalar(
            select(ExperimentVersion.id).where(ExperimentVersion.experiment_id == experiment_id)
        ) is None


def test_delete_account_rejects_wrong_current_password() -> None:
    client = _new_client()
    user = _register_user(client, "delete-wrong-password@example.com")

    response = client.request(
        "DELETE",
        "/api/auth/account",
        json={"current_password": "WrongPassword1!"},
    )

    assert response.status_code == 400
    assert "hasło jest nieprawidłowe" in response.json()["detail"].lower()
    assert client.get("/api/auth/session").json()["authenticated"] is True
    with SessionLocal() as db:
        assert db.get(User, user["id"]) is not None


def test_delete_account_requires_current_password() -> None:
    client = _new_client()
    user = _register_user(client, "delete-missing-password@example.com")

    response = client.request("DELETE", "/api/auth/account", json={})

    assert response.status_code == 422
    assert client.get("/api/auth/session").json()["authenticated"] is True
    with SessionLocal() as db:
        assert db.get(User, user["id"]) is not None


def test_delete_account_requires_authentication() -> None:
    client = _new_client()

    response = client.request(
        "DELETE",
        "/api/auth/account",
        json={"current_password": "StrongPass1!"},
    )

    assert response.status_code == 401