import asyncio
import json
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ["DATABASE_URL"] = "sqlite:///./test_promptlab.db"
os.environ["SECRET_KEY"] = "test-secret-key"
os.environ["GEMINI_API_KEY"] = "fake-test-key"

from fastapi.testclient import TestClient

from app.database import Base, engine, init_db
from app.main import app
from app.routers.experiments import _ExpEvalLLM
from app.routers.prompts import _AnalysisLLM, _RefineLLM, _VariantsLLM
from app.schemas import PromptVariantOut
from app.services.gemini import generate_structured
from app.services.prompt_guard import (
    ensure_variant_completeness,
    extract_critical_manifest,
    find_missing_identifiers,
    normalize_three_variants,
)

DETAILED_TECH_PROMPT = """Zaimplementuj serwis eksportu raportów PDF i CSV w istniejącej aplikacji FastAPI (Python 3.12, SQLAlchemy >=2.0, Pydantic v2).

Struktura katalogów:
backend/
├── app/
│   ├── routers/
│   │   └── reports.py
│   ├── services/
│   │   ├── pdf_renderer.py
│   │   └── csv_exporter.py
│   ├── schemas.py
│   └── config.py
└── tests/
    └── test_reports_export.py

Wymagania techniczne i komponenty:
- W pliku backend/app/routers/reports.py utwórz endpoint `POST /api/reports/export` przyjmujący model `ReportExportRequest`.
- W backend/app/services/pdf_renderer.py zaimplementuj klasę `PdfReportRenderer` z metodą asynchroniczną `render_async(session_id: int, locale: str = "pl-PL")`.
- W backend/app/services/csv_exporter.py dodaj funkcję `export_rows_to_csv` używającą kodowania `UTF-8-SIG` oraz separatora `;`.
- Konfiguracja w backend/app/config.py musi odczytywać zmienną środowiskową `REPORTS_MAX_ROWS=50000` oraz `REPORTS_TIMEOUT_SECONDS=30`.
- Użyj bibliotek `weasyprint==62.3` oraz `httpx>=0.27.0`; nie używaj `celery` ani `redis`.

Ograniczenia implementacyjne:
- Maksymalny czas generowania pojedynczego raportu: 3000 ms dla 1000 rekordów.
- Endpoint musi zwracać kod HTTP 422 dla pustej listy kolumn oraz HTTP 404, gdy `session_id` nie istnieje.
- Zabrania się zapisywania plików tymczasowych na dysku (wszystko w pamięci `io.BytesIO`).

Kryteria akceptacji:
- Wszystkie testy w backend/tests/test_reports_export.py przechodzą pod `pytest -v`.
- Nagłówek odpowiedzi zawiera `Content-Disposition: attachment; filename="report.pdf"`.
- Brak wycieku danych między użytkownikami (`user_id` weryfikowany przez `get_current_user`).
"""

EXPECTED_CRITICAL_IDENTIFIERS = [
    "FastAPI",
    "3.12",
    ">=2.0",
    "backend/app/routers/reports.py",
    "backend/app/services/pdf_renderer.py",
    "backend/app/services/csv_exporter.py",
    "backend/app/config.py",
    "backend/tests/test_reports_export.py",
    "POST /api/reports/export",
    "ReportExportRequest",
    "PdfReportRenderer",
    "render_async",
    "session_id",
    "export_rows_to_csv",
    "UTF-8-SIG",
    "REPORTS_MAX_ROWS=50000",
    "REPORTS_TIMEOUT_SECONDS=30",
    "weasyprint==62.3",
    "httpx>=0.27.0",
    "io.BytesIO",
    "pytest",
    "get_current_user",
]


def setup_module() -> None:
    Base.metadata.drop_all(bind=engine)
    init_db()


client = TestClient(app)


def test_extract_critical_manifest_on_detailed_prompt() -> None:
    manifest = extract_critical_manifest(DETAILED_TECH_PROMPT)
    joined = "\n".join(manifest.identifiers)
    for expected in EXPECTED_CRITICAL_IDENTIFIERS:
        assert expected in joined, f"Brak oczekiwanego identyfikatora w manifeście: {expected}"
    assert len(manifest.requirement_lines) >= 8


def test_extract_critical_manifest_no_false_positives_on_plain_polish() -> None:
    plain = (
        "Napisz krótki post w mediach społecznościowych o produktywności w pracy zdalnej. "
        "Uwzględnij 3 wskazówki oraz pytanie na koniec. Styl przyjazny, tak/nie, ok. 1/10 tekstu jako wstęp."
    )
    manifest = extract_critical_manifest(plain)
    assert manifest.identifiers == []


def test_detailed_prompt_preserves_all_identifiers_across_all_three_variants() -> None:
    manifest = extract_critical_manifest(DETAILED_TECH_PROMPT)
    all_details_block = "\n".join(f"- {item}" for item in manifest.identifiers)

    complete_variants = _VariantsLLM(
        variants=[
            PromptVariantOut(
                name="Krótki",
                style="krotki",
                explanation="Zwięzła specyfikacja.",
                content=(
                    "Zaimplementuj eksport PDF/CSV w FastAPI (Python 3.12, SQLAlchemy >=2.0, Pydantic v2). "
                    "Pliki: backend/app/routers/reports.py, backend/app/services/pdf_renderer.py, "
                    "backend/app/services/csv_exporter.py, backend/app/schemas.py, backend/app/config.py, "
                    "backend/tests/test_reports_export.py.\n"
                    f"{all_details_block}\n"
                    "Limit 3000 ms dla 1000 rekordów, HTTP 422 i HTTP 404, bez zapisu na dysk."
                ),
            ),
            PromptVariantOut(
                name="Rozbudowany",
                style="rozbudowany",
                explanation="Pełna specyfikacja techniczna.",
                content=f"Rola: Senior Backend Engineer.\n\nWymagania:\n{DETAILED_TECH_PROMPT}",
            ),
            PromptVariantOut(
                name="Krok po kroku",
                style="krok_po_kroku",
                explanation="Plan realizacji krok po kroku.",
                content=f"Krok 1-5 realizujące dokładnie:\n{DETAILED_TECH_PROMPT}",
            ),
        ]
    )

    mock_gen = AsyncMock(return_value=complete_variants)
    with patch("app.routers.prompts.generate_structured", new=mock_gen):
        response = client.post(
            "/api/prompts/generate",
            json={"prompt": DETAILED_TECH_PROMPT, "category": "Programowanie"},
        )

    assert response.status_code == 200
    assert mock_gen.await_count == 1
    body = response.json()
    assert len(body["variants"]) == 3
    assert [v["style"] for v in body["variants"]] == ["krotki", "rozbudowany", "krok_po_kroku"]

    for variant in body["variants"]:
        missing = find_missing_identifiers(variant["content"], manifest.identifiers)
        assert missing == [], f"Wariant {variant['style']} pominął: {missing}"


def test_self_healing_repair_recovers_omitted_details_in_lossy_variants() -> None:
    manifest = extract_critical_manifest(DETAILED_TECH_PROMPT)

    # First LLM response omits paths, classes, and library versions in 'krotki' and 'krok_po_kroku'
    lossy_first_pass = _VariantsLLM(
        variants=[
            PromptVariantOut(
                name="Krótki",
                style="krotki",
                explanation="Zwięzły.",
                content="Dodaj eksport raportów PDF i CSV w odpowiednich plikach backendu FastAPI.",
            ),
            PromptVariantOut(
                name="Rozbudowany",
                style="rozbudowany",
                explanation="Rozbudowany.",
                content=DETAILED_TECH_PROMPT,
            ),
            PromptVariantOut(
                name="Krok po kroku",
                style="krok_po_kroku",
                explanation="Kroki.",
                content="Krok 1: Utwórz endpoint eksportu. Krok 2: Napisz testy.",
            ),
        ]
    )

    # Repair pass restores all missing details
    repaired_second_pass = _VariantsLLM(
        variants=[
            PromptVariantOut(
                name="Krótki",
                style="krotki",
                explanation="Zwięzły i kompletny.",
                content=f"Specyfikacja skondensowana:\n{DETAILED_TECH_PROMPT}",
            ),
            PromptVariantOut(
                name="Rozbudowany",
                style="rozbudowany",
                explanation="Rozbudowany.",
                content=DETAILED_TECH_PROMPT,
            ),
            PromptVariantOut(
                name="Krok po kroku",
                style="krok_po_kroku",
                explanation="Kroki z pełnymi detalami.",
                content=f"Kroki realizacji:\n{DETAILED_TECH_PROMPT}",
            ),
        ]
    )

    mock_gen = AsyncMock(side_effect=[lossy_first_pass, repaired_second_pass])
    with patch("app.routers.prompts.generate_structured", new=mock_gen):
        response = client.post(
            "/api/prompts/generate",
            json={"prompt": DETAILED_TECH_PROMPT, "category": "Programowanie"},
        )

    assert response.status_code == 200
    assert mock_gen.await_count == 2
    for variant in response.json()["variants"]:
        missing = find_missing_identifiers(variant["content"], manifest.identifiers)
        assert missing == []


def test_deterministic_fallback_guarantees_zero_loss_even_if_repair_is_still_lossy() -> None:
    manifest = extract_critical_manifest(DETAILED_TECH_PROMPT)
    stubborn_lossy = _VariantsLLM(
        variants=[
            PromptVariantOut(
                name="Krótki",
                style="krotki",
                explanation="Krótki.",
                content="Zrób eksport PDF.",
            ),
            PromptVariantOut(
                name="Rozbudowany",
                style="rozbudowany",
                explanation="Rozbudowany.",
                content="Zrób eksport PDF i CSV.",
            ),
            PromptVariantOut(
                name="Krok po kroku",
                style="krok_po_kroku",
                explanation="Kroki.",
                content="1. Zrób eksport.",
            ),
        ]
    )

    mock_gen = AsyncMock(side_effect=[stubborn_lossy, stubborn_lossy])
    with patch("app.routers.prompts.generate_structured", new=mock_gen):
        response = client.post(
            "/api/prompts/generate",
            json={"prompt": DETAILED_TECH_PROMPT},
        )

    assert response.status_code == 200
    for variant in response.json()["variants"]:
        missing = find_missing_identifiers(variant["content"], manifest.identifiers)
        assert missing == []


def test_short_prompt_workflow() -> None:
    short_prompt = "Napisz maila do klienta z prośbą o akceptację kosztorysu."
    llm_out = _VariantsLLM(
        variants=[
            PromptVariantOut(name="Krótki", style="krotki", explanation="Krótki", content=short_prompt),
            PromptVariantOut(name="Rozbudowany", style="rozbudowany", explanation="Pełny", content=f"Rola: Account Manager. {short_prompt}"),
            PromptVariantOut(name="Krok po kroku", style="krok_po_kroku", explanation="Kroki", content=f"1. Przywitanie. 2. {short_prompt}"),
        ]
    )
    with patch("app.routers.prompts.generate_structured", new=AsyncMock(return_value=llm_out)):
        res = client.post("/api/prompts/generate", json={"prompt": short_prompt})
    assert res.status_code == 200
    assert len(res.json()["variants"]) == 3


def test_very_long_prompt_over_2000_chars_is_accepted_and_preserved() -> None:
    long_prompt = DETAILED_TECH_PROMPT + "\n" + ("Dodatkowy moduł `audit_logger.py` w `backend/app/services/audit_logger.py`.\n" * 40)
    assert len(long_prompt) > 3500
    manifest = extract_critical_manifest(long_prompt)

    llm_out = _VariantsLLM(
        variants=[
            PromptVariantOut(name="Krótki", style="krotki", explanation="Krótki", content=long_prompt),
            PromptVariantOut(name="Rozbudowany", style="rozbudowany", explanation="Rozbudowany", content=long_prompt),
            PromptVariantOut(name="Krok po kroku", style="krok_po_kroku", explanation="Kroki", content=long_prompt),
        ]
    )
    with patch("app.routers.prompts.generate_structured", new=AsyncMock(return_value=llm_out)):
        res = client.post("/api/prompts/generate", json={"prompt": long_prompt})
    assert res.status_code == 200
    for variant in res.json()["variants"]:
        assert find_missing_identifiers(variant["content"], manifest.identifiers) == []


def test_prompt_with_special_characters_and_multiple_paths() -> None:
    special_prompt = (
        "Zwaliduj ścieżki `C:\\app\\data\\in.json`, `/var/log/app/error.log` oraz `./frontend/next.config.mjs`. "
        "Użyj wyrażenia regularnego `^[a-zA-Z0-9_.-]+@[a-zA-Z0-9-]+\\.[a-zA-Z]{2,}$` i obsłuż znaki: "
        "ąężźśćńół, cudzysłowy \"podwójne\", 'pojedyncze', nawiasy <T> oraz zmienne $HOME i ${API_URL}."
    )
    manifest = extract_critical_manifest(special_prompt)
    assert "C:\\app\\data\\in.json" in manifest.identifiers
    assert "/var/log/app/error.log" in manifest.identifiers
    assert "./frontend/next.config.mjs" in manifest.identifiers

    variant = ensure_variant_completeness(
        PromptVariantOut(name="Krótki", style="krotki", explanation="Opis", content="Zwaliduj dane wejściowe."),
        manifest.identifiers,
    )
    assert find_missing_identifiers(variant.content, manifest.identifiers) == []


def test_repeated_requirements_are_deduplicated_cleanly() -> None:
    repeated_prompt = (
        "- Użyj pliku `backend/app/main.py` i funkcji `init_db`.\n"
        "- Użyj pliku `backend/app/main.py` i funkcji `init_db`.\n"
        "- Zachowaj zgodność z `Python 3.12`.\n"
        "- Zachowaj zgodność z `Python 3.12`.\n"
    )
    manifest = extract_critical_manifest(repeated_prompt)
    assert manifest.identifiers.count("backend/app/main.py") == 1
    assert manifest.identifiers.count("init_db") == 1
    assert manifest.identifiers.count("Python 3.12") == 1
    assert len(manifest.requirement_lines) == 2


def test_incomplete_api_response_missing_styles_is_normalized_to_three_variants() -> None:
    partial_llm = _VariantsLLM(
        variants=[
            PromptVariantOut(
                name="Krótki",
                style="krotki",
                explanation="Tylko jeden wariant zwrócony przez model.",
                content="Zmodyfikuj plik `backend/app/config.py` oraz klasę `Settings`.",
            )
        ]
    )
    prompt = "Zmodyfikuj plik `backend/app/config.py` oraz klasę `Settings`."
    with patch("app.routers.prompts.generate_structured", new=AsyncMock(return_value=partial_llm)):
        res = client.post("/api/prompts/generate", json={"prompt": prompt})

    assert res.status_code == 200
    variants = res.json()["variants"]
    assert len(variants) == 3
    assert [v["style"] for v in variants] == ["krotki", "rozbudowany", "krok_po_kroku"]
    for v in variants:
        assert "backend/app/config.py" in v["content"]
        assert "Settings" in v["content"]


def test_refine_skroc_preserves_critical_identifiers() -> None:
    prompt = (
        "W pliku `backend/app/services/gemini.py` popraw funkcję `_generate_content_with_retry` "
        "dla modelu `gemini-3.5-flash-lite` z limitem `ai_timeout_seconds`."
    )
    lossy_refine = _RefineLLM(content="Popraw funkcję ponawiania połączeń z modelem.")
    with patch("app.routers.prompts.generate_structured", new=AsyncMock(return_value=lossy_refine)):
        res = client.post("/api/prompts/refine", json={"prompt": prompt, "action": "skroc"})

    assert res.status_code == 200
    content = res.json()["content"]
    assert "backend/app/services/gemini.py" in content
    assert "_generate_content_with_retry" in content
    assert "gemini-3.5-flash-lite" in content
    assert "ai_timeout_seconds" in content


def test_normalize_three_variants_orders_and_deduplicates() -> None:
    raw = [
        PromptVariantOut(name="Kroki", style="krok_po_kroku", explanation="E3", content="C3"),
        PromptVariantOut(name="Krótki", style="krotki", explanation="E1", content="C1"),
        PromptVariantOut(name="Duplikat", style="krotki", explanation="E1b", content="C1b"),
        PromptVariantOut(name="Rozbudowany", style="rozbudowany", explanation="E2", content="C2"),
    ]
    out = normalize_three_variants(raw)
    assert [v.style for v in out] == ["krotki", "rozbudowany", "krok_po_kroku"]
    assert out[0].content == "C1"


def test_generate_structured_avoids_mldev_response_schema_for_dict_models() -> None:
    """Ensure GenerateContentConfig does not pass response_schema that fails with dict fields in Developer API."""
    analysis_payload = {
        "summary": "Krótki opis.",
        "issues": [{"area": "Kontekst", "detail": "Brak odbiorcy."}],
        "missing_context": ["Odbiorca"],
        "missing_constraints": [],
        "ambiguity": [],
        "expected_format": "E-mail",
        "hallucination_risks": [],
        "clarifying_questions": ["Kto jest odbiorcą?"],
    }
    captured_configs = []

    async def fake_generate_content(*, model, contents, config):  # noqa: ANN001, ARG001
        captured_configs.append(config)
        return SimpleNamespace(text=json.dumps(analysis_payload, ensure_ascii=False))

    fake_client = SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(generate_content=AsyncMock(side_effect=fake_generate_content))
        )
    )

    with patch("app.services.gemini._client", return_value=fake_client):
        result = asyncio.run(
            generate_structured(
                user_prompt="Przeanalizuj prompt",
                schema=_AnalysisLLM,
                temperature=0.3,
            )
        )

    assert result.summary == "Krótki opis."
    assert len(captured_configs) == 1
    assert getattr(captured_configs[0], "response_schema", None) is None
    assert captured_configs[0].response_mime_type == "application/json"

    exp_payload = {
        "rows": [
            {
                "criterion": "Kompletność",
                "scores": {"V1": 8.0, "V2": 9.5},
                "feedback": {"V1": "OK", "V2": "Bardzo dobrze"},
            }
        ]
    }
    fake_client_exp = SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(
                generate_content=AsyncMock(
                    return_value=SimpleNamespace(text=json.dumps(exp_payload, ensure_ascii=False))
                )
            )
        )
    )
    with patch("app.services.gemini._client", return_value=fake_client_exp):
        exp_result = asyncio.run(
            generate_structured(
                user_prompt="Oceń eksperyment",
                schema=_ExpEvalLLM,
                temperature=0.25,
            )
        )
    assert exp_result.rows[0].scores["V2"] == 9.5