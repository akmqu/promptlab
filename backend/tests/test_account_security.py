from __future__ import annotations

from datetime import timedelta
import os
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
    PromptSession,
    PromptVariant,
    User,
)
from app.security import hash_verification_token, rate_limiter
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
    _reset_state()
    yield
    get_settings.cache_clear()


def _new_client() -> TestClient:
    from app.main import app

    return TestClient(app, headers=CSRF_HEADERS)


def _register_user(client: TestClient, email: str, password: str = "StrongPass1!", display_name: str = "Tester") -> dict:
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
        ("OldPass123!", "User@example.com1", "User@example.com1"),  # wait: valid distinct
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
# 2. TESTY WERYFIKACJI ADRESU E-MAIL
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