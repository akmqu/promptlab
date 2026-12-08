import os

os.environ["DATABASE_URL"] = "sqlite:///./test_promptlab.db"
os.environ["SECRET_KEY"] = "test-secret-key"
os.environ["GEMINI_API_KEY"] = ""
os.environ["SMTP_HOST"] = ""

from fastapi.testclient import TestClient
import pytest

from app.config import get_settings
from app.database import Base, engine, init_db
from app.main import app
from app.security import rate_limiter

CSRF_HEADERS = {"X-Requested-With": "XMLHttpRequest"}


def setup_module() -> None:
    os.environ["GEMINI_API_KEY"] = ""
    os.environ["SMTP_HOST"] = ""
    get_settings.cache_clear()
    Base.metadata.drop_all(bind=engine)
    init_db()
    rate_limiter.reset()


def teardown_module() -> None:
    get_settings.cache_clear()


client = TestClient(app, headers=CSRF_HEADERS)


def test_health() -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_register_login_and_me() -> None:
    register = client.post(
        "/api/auth/register",
        json={"email": "anna@example.com", "password": "Secret123!", "display_name": "Anna"},
    )
    assert register.status_code == 201
    body = register.json()
    assert body["email"] == "anna@example.com"
    assert body["email_verified"] is False

    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["display_name"] == "Anna"

    client.post("/api/auth/logout")
    assert client.get("/api/auth/me").status_code == 401

    login = client.post(
        "/api/auth/login",
        json={"email": "anna@example.com", "password": "Secret123!"},
    )
    assert login.status_code == 200


def test_history_ownership() -> None:
    client.post("/api/auth/logout")
    a = client.post(
        "/api/auth/register",
        json={"email": "a@example.com", "password": "Secret123!", "display_name": "Alice"},
    )
    assert a.status_code == 201
    created = client.post(
        "/api/history",
        json={"original_prompt": "Napisz maila", "category": "Pisanie", "variants": []},
    )
    assert created.status_code == 201
    session_id = created.json()["id"]

    client.post("/api/auth/logout")
    client.post(
        "/api/auth/register",
        json={"email": "b@example.com", "password": "Secret123!", "display_name": "Bob"},
    )
    forbidden = client.get(f"/api/history/{session_id}")
    assert forbidden.status_code == 404
    deleted = client.delete(f"/api/history/{session_id}")
    assert deleted.status_code == 404


def test_examples_endpoint() -> None:
    response = client.get("/api/examples")
    assert response.status_code == 200
    assert len(response.json()) == 10


def test_analyze_without_gemini_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "")
    get_settings.cache_clear()
    try:
        response = client.post(
            "/api/prompts/analyze",
            json={"prompt": "Napisz plan marketingowy"},
        )
        assert response.status_code == 503
    finally:
        get_settings.cache_clear()