from __future__ import annotations

import json
import math
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.deps import get_current_user
from app.models import Experiment, ExperimentVersion
from app.routers import experiments as experiments_router
from app.services.evaluation_summary import (
    evaluate_and_summarize_rows,
    validate_score_value,
)


# ---------------------------------------------------------------------------
# 1. Testy jednostkowe walidacji pojedynczych ocen (validate_score_value)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (1, 1.0),
        (1.0, 1.0),
        (5.5, 5.5),
        (8, 8.0),
        (10, 10.0),
        (10.0, 10.0),
    ],
)
def test_validate_score_value_accepts_valid_numbers_in_range(raw: Any, expected: float) -> None:
    value, warning = validate_score_value(raw)
    assert value == expected
    assert warning is None


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_validate_score_value_treats_none_and_blank_as_missing_without_warning(raw: Any) -> None:
    value, warning = validate_score_value(raw)
    assert value is None
    assert warning is None


@pytest.mark.parametrize(
    "invalid_raw",
    [
        True,
        False,
        "8.5",
        "N/A",
        "brak",
        float("nan"),
        float("inf"),
        float("-inf"),
        0,
        0.99,
        -3.5,
        10.01,
        11,
        [8],
        {"score": 8},
    ],
)
def test_validate_score_value_rejects_invalid_types_and_out_of_scale(invalid_raw: Any) -> None:
    value, warning = validate_score_value(invalid_raw)
    assert value is None
    assert warning is not None
    assert len(warning) > 0


# ---------------------------------------------------------------------------
# 2. Testy agregacji, rankingu, remisów i dokładności obliczeń
# ---------------------------------------------------------------------------


def test_complete_three_variant_evaluation_identifies_clear_winner() -> None:
    criteria = [
        "Jasność celu",
        "Kontekst",
        "Precyzja instrukcji",
        "Format odpowiedzi",
        "Kompletność",
    ]
    raw_rows = [
        {"criterion": "Jasność celu", "scores": {"V1": 7.0, "V2": 9.0, "V3": 8.0}, "feedback": {}},
        {"criterion": "Kontekst", "scores": {"V1": 6.5, "V2": 8.5, "V3": 7.5}, "feedback": {}},
        {"criterion": "Precyzja instrukcji", "scores": {"V1": 7.5, "V2": 9.5, "V3": 8.0}, "feedback": {}},
        {"criterion": "Format odpowiedzi", "scores": {"V1": 7.0, "V2": 9.0, "V3": 8.5}, "feedback": {}},
        {"criterion": "Kompletność", "scores": {"V1": 7.0, "V2": 9.0, "V3": 8.0}, "feedback": {}},
    ]

    result = evaluate_and_summarize_rows(
        raw_rows=raw_rows,
        expected_criteria=criteria,
        variant_labels=["V1", "V2", "V3"],
    )
    summary = result.summary

    assert summary.outcome == "winner"
    assert summary.is_comparable is True
    assert summary.is_complete is True
    assert summary.best_variants == ["V2"]
    assert summary.warnings == []

    by_label = {v.variant_label: v for v in summary.variants}
    assert by_label["V2"].average_score == 9.0
    assert by_label["V2"].is_best is True
    assert by_label["V2"].rank == 1
    assert by_label["V2"].available_count == 5
    assert by_label["V2"].total_criteria_count == 5
    assert by_label["V2"].is_complete is True

    assert by_label["V3"].average_score == 8.0
    assert by_label["V3"].is_best is False
    assert by_label["V3"].rank == 2

    assert by_label["V1"].average_score == 7.0
    assert by_label["V1"].is_best is False
    assert by_label["V1"].rank == 3


def test_exact_arithmetic_avoids_floating_point_drift_and_distinguishes_close_scores() -> None:
    criteria = ["C1", "C2", "C3"]
    # (8.1 + 8.2 + 8.3) / 3 = 8.200000000000001 w IEEE-754 float, dokładnie 8.2
    raw_rows = [
        {"criterion": "C1", "scores": {"V1": 8.1, "V2": 8.21, "V3": 8.2}},
        {"criterion": "C2", "scores": {"V1": 8.2, "V2": 8.20, "V3": 8.2}},
        {"criterion": "C3", "scores": {"V1": 8.3, "V2": 8.20, "V3": 8.2}},
    ]

    result = evaluate_and_summarize_rows(
        raw_rows=raw_rows,
        expected_criteria=criteria,
        variant_labels=["V1", "V2", "V3"],
    )
    by_label = {v.variant_label: v for v in result.summary.variants}

    # V1 i V3 mają identyczną dokładną średnią 8.2 (ułamek 41/5) -> remis na 1. miejscu
    # V2 ma 24.61 / 3 = 8.203333... -> wygrywa z V1 i V3!
    assert result.summary.outcome == "winner"
    assert result.summary.best_variants == ["V2"]
    assert by_label["V2"].average_score == 8.2
    assert by_label["V2"].exact_numerator == 2461
    assert by_label["V2"].exact_denominator == 300
    assert by_label["V1"].exact_numerator == 41
    assert by_label["V1"].exact_denominator == 5
    assert by_label["V3"].exact_numerator == 41
    assert by_label["V3"].exact_denominator == 5
    assert by_label["V1"].rank == 2
    assert by_label["V3"].rank == 2


def test_tie_between_two_variants_marks_both_as_best_without_arbitrary_tiebreak() -> None:
    criteria = ["Jasność celu", "Kontekst", "Kompletność"]
    raw_rows = [
        {"criterion": "Jasność celu", "scores": {"V1": 9.0, "V2": 7.0, "V3": 8.0}},
        {"criterion": "Kontekst", "scores": {"V1": 8.0, "V2": 7.5, "V3": 9.0}},
        {"criterion": "Kompletność", "scores": {"V1": 8.5, "V2": 7.5, "V3": 8.5}},
    ]

    result = evaluate_and_summarize_rows(
        raw_rows=raw_rows,
        expected_criteria=criteria,
        variant_labels=["V1", "V2", "V3"],
    )
    summary = result.summary

    assert summary.outcome == "tie"
    assert summary.is_comparable is True
    assert summary.best_variants == ["V1", "V3"]
    assert "V1 i V3" in summary.message

    by_label = {v.variant_label: v for v in summary.variants}
    assert by_label["V1"].is_best is True
    assert by_label["V1"].rank == 1
    assert by_label["V1"].status_label == "Najlepszy wariant (remis)"

    assert by_label["V3"].is_best is True
    assert by_label["V3"].rank == 1
    assert by_label["V3"].status_label == "Najlepszy wariant (remis)"

    assert by_label["V2"].is_best is False
    assert by_label["V2"].rank == 3


def test_tie_across_all_three_variants() -> None:
    criteria = ["K1", "K2"]
    raw_rows = [
        {"criterion": "K1", "scores": {"V1": 7.0, "V2": 8.0, "V3": 6.0}},
        {"criterion": "K2", "scores": {"V1": 7.0, "V2": 6.0, "V3": 8.0}},
    ]

    result = evaluate_and_summarize_rows(
        raw_rows=raw_rows,
        expected_criteria=criteria,
        variant_labels=["V1", "V2", "V3"],
    )

    assert result.summary.outcome == "tie"
    assert result.summary.best_variants == ["V1", "V2", "V3"]
    assert all(v.is_best and v.rank == 1 for v in result.summary.variants)


# ---------------------------------------------------------------------------
# 3. Testy niekompletnych danych, porównywalności i braku wyników
# ---------------------------------------------------------------------------


def test_incomparable_when_variants_have_different_number_of_evaluated_criteria() -> None:
    # V1 ma pojedynczą ocenę 9.5 (1/4), V2 ma komplet ocen ze średnią 8.5 (4/4).
    # V1 nie może zostać ogłoszony zwycięzcą na podstawie niepełnych danych.
    criteria = ["C1", "C2", "C3", "C4"]
    raw_rows = [
        {"criterion": "C1", "scores": {"V1": 9.5, "V2": 8.5, "V3": 8.0}},
        {"criterion": "C2", "scores": {"V1": None, "V2": 8.5, "V3": 8.0}},
        {"criterion": "C3", "scores": {"V1": None, "V2": 8.5, "V3": 8.0}},
        {"criterion": "C4", "scores": {"V1": None, "V2": 8.5, "V3": 8.0}},
    ]

    result = evaluate_and_summarize_rows(
        raw_rows=raw_rows,
        expected_criteria=criteria,
        variant_labels=["V1", "V2", "V3"],
    )
    summary = result.summary

    assert summary.outcome == "incomparable"
    assert summary.is_comparable is False
    assert summary.is_complete is False
    assert summary.best_variants == []
    assert all(v.is_best is False for v in summary.variants)

    by_label = {v.variant_label: v for v in summary.variants}
    assert by_label["V1"].average_score == 9.5
    assert by_label["V1"].available_count == 1
    assert by_label["V1"].is_complete is False
    assert by_label["V2"].average_score == 8.5
    assert by_label["V2"].available_count == 4
    assert by_label["V2"].is_complete is True


def test_incomparable_when_variants_evaluated_on_disjoint_criteria_subsets() -> None:
    criteria = ["C1", "C2", "C3"]
    raw_rows = [
        {"criterion": "C1", "scores": {"V1": 9.0, "V2": None}},
        {"criterion": "C2", "scores": {"V1": 8.0, "V2": 9.5}},
        {"criterion": "C3", "scores": {"V1": None, "V2": 8.5}},
    ]

    result = evaluate_and_summarize_rows(
        raw_rows=raw_rows,
        expected_criteria=criteria,
        variant_labels=["V1", "V2"],
    )

    assert result.summary.outcome == "incomparable"
    assert result.summary.is_comparable is False
    assert result.summary.best_variants == []


def test_partial_evaluation_on_identical_criteria_subset_allows_comparable_winner() -> None:
    criteria = ["C1", "C2", "C3", "C4"]
    raw_rows = [
        {"criterion": "C1", "scores": {"V1": 7.0, "V2": 9.0, "V3": 8.0}},
        {"criterion": "C2", "scores": {"V1": 8.0, "V2": 9.0, "V3": 8.0}},
        {"criterion": "C3", "scores": {"V1": None, "V2": None, "V3": None}},
        {"criterion": "C4", "scores": {"V1": None, "V2": None, "V3": None}},
    ]

    result = evaluate_and_summarize_rows(
        raw_rows=raw_rows,
        expected_criteria=criteria,
        variant_labels=["V1", "V2", "V3"],
    )
    summary = result.summary

    assert summary.outcome == "winner"
    assert summary.is_comparable is True
    assert summary.is_complete is False
    assert summary.best_variants == ["V2"]
    assert summary.comparability_note is not None
    assert "2/4" in summary.comparability_note


def test_single_evaluated_variant_returns_insufficient_variants_without_winner() -> None:
    criteria = ["C1", "C2"]
    raw_rows = [
        {"criterion": "C1", "scores": {"V1": None, "V2": 8.5, "V3": None}},
        {"criterion": "C2", "scores": {"V1": None, "V2": 9.5, "V3": None}},
    ]

    result = evaluate_and_summarize_rows(
        raw_rows=raw_rows,
        expected_criteria=criteria,
        variant_labels=["V1", "V2", "V3"],
    )
    summary = result.summary

    assert summary.outcome == "insufficient_variants"
    assert summary.is_comparable is False
    assert summary.best_variants == []

    by_label = {v.variant_label: v for v in summary.variants}
    assert by_label["V2"].average_score == 9.0
    assert by_label["V2"].is_best is False
    assert by_label["V1"].average_score is None
    assert by_label["V3"].average_score is None


def test_no_valid_scores_returns_no_data_and_never_zero_average() -> None:
    criteria = ["C1", "C2"]
    raw_rows = [
        {"criterion": "C1", "scores": {"V1": None, "V2": float("nan"), "V3": 0}},
        {"criterion": "C2", "scores": {"V1": "brak", "V2": True, "V3": 12}},
    ]

    result = evaluate_and_summarize_rows(
        raw_rows=raw_rows,
        expected_criteria=criteria,
        variant_labels=["V1", "V2", "V3"],
    )
    summary = result.summary

    assert summary.outcome == "no_data"
    assert summary.is_comparable is False
    assert summary.is_complete is False
    assert summary.best_variants == []
    assert all(v.average_score is None and v.has_data is False for v in summary.variants)
    assert len(summary.warnings) == 5


def test_duplicate_criteria_unknown_variants_and_missing_rows_are_handled_safely() -> None:
    criteria = ["Jasność celu", "Kontekst", "Kompletność"]
    raw_rows = [
        {
            "criterion": "Jasność celu",
            "scores": {"V1": 8.0, "V2": 9.0, "V4": 10.0},
            "feedback": {"V1": "OK", "V4": "Ignorowany"},
        },
        {
            "criterion": "jasność celu",  # duplikat po normalizacji wielkości liter
            "scores": {"V1": 1.0, "V2": 1.0},
        },
        {
            "criterion": "Nieznane kryterium",
            "scores": {"V1": 10.0, "V2": 10.0},
        },
        {
            "criterion": "Kontekst",
            "scores": {"V1": 6.0, "V2": 7.0},
        },
        # Brak wiersza dla "Kompletność" -> uzupełniany jako None dla obu wariantów
    ]

    result = evaluate_and_summarize_rows(
        raw_rows=raw_rows,
        expected_criteria=criteria,
        variant_labels=["V1", "V2"],
    )
    summary = result.summary

    assert [r.criterion for r in result.rows] == criteria
    assert summary.outcome == "winner"
    assert summary.best_variants == ["V2"]
    assert summary.is_complete is False

    by_label = {v.variant_label: v for v in summary.variants}
    assert by_label["V1"].average_score == 7.0
    assert by_label["V1"].available_count == 2
    assert by_label["V1"].missing_criteria == ["Kompletność"]
    assert by_label["V2"].average_score == 8.0
    assert len(summary.warnings) >= 4


# ---------------------------------------------------------------------------
# 4. Testy integracyjne API eksperymentów (POST /evaluate, PUT, GET legacy)
# ---------------------------------------------------------------------------


@pytest.fixture()
def experiments_client():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)

    app = FastAPI()
    app.include_router(experiments_router.router, prefix="/api")

    def override_get_db():
        db: Session = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1)

    with TestClient(app) as client:
        yield client, TestingSessionLocal


def test_evaluate_endpoint_returns_and_persists_summary_and_invalidates_on_edit(
    experiments_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _session_factory = experiments_client

    create_resp = client.post(
        "/api/experiments",
        json={
            "title": "Test podsumowania",
            "criteria": ["Jasność celu", "Kontekst", "Kompletność"],
            "versions": [
                {"label": "V1", "content": "Krótki prompt"},
                {"label": "V2", "content": "Rozbudowany prompt"},
                {"label": "V3", "content": "Prompt krok po kroku"},
            ],
        },
    )
    assert create_resp.status_code == 201
    exp_id = create_resp.json()["id"]

    async def fake_generate_structured(*, user_prompt: str, schema: Any, temperature: float = 0.25):
        return schema(
            rows=[
                {"criterion": "Jasność celu", "scores": {"V1": 7.0, "V2": 9.0, "V3": 8.0}, "feedback": {}},
                {"criterion": "Kontekst", "scores": {"V1": 7.0, "V2": 9.5, "V3": 8.5}, "feedback": {}},
                {"criterion": "Kompletność", "scores": {"V1": 7.0, "V2": 8.5, "V3": 7.5}, "feedback": {}},
            ]
        )

    monkeypatch.setattr(experiments_router, "generate_structured", fake_generate_structured)

    eval_resp = client.post(f"/api/experiments/{exp_id}/evaluate", json={})
    assert eval_resp.status_code == 200
    body = eval_resp.json()

    assert body["summary"]["outcome"] == "winner"
    assert body["summary"]["best_variants"] == ["V2"]
    v2_summary = next(v for v in body["summary"]["variants"] if v["variant_label"] == "V2")
    assert v2_summary["average_score"] == 9.0
    assert v2_summary["is_best"] is True

    # Zapisany eksperyment zawiera zserializowane podsumowanie
    get_resp = client.get(f"/api/experiments/{exp_id}")
    assert get_resp.status_code == 200
    stored_eval = json.loads(get_resp.json()["evaluation_json"])
    assert stored_eval["summary"]["best_variants"] == ["V2"]

    # Zmiana samego tytułu nie unieważnia zapisanej ewaluacji
    title_update = client.put(f"/api/experiments/{exp_id}", json={"title": "Nowy tytuł"})
    assert title_update.status_code == 200
    assert title_update.json()["evaluation_json"] is not None

    # Zmiana treści wersji unieważnia przestarzałe wyniki ewaluacji
    version_update = client.put(
        f"/api/experiments/{exp_id}",
        json={
            "versions": [
                {"label": "V1", "content": "Zmieniony prompt V1"},
                {"label": "V2", "content": "Rozbudowany prompt"},
                {"label": "V3", "content": "Prompt krok po kroku"},
            ]
        },
    )
    assert version_update.status_code == 200
    assert version_update.json()["evaluation_json"] is None


def test_legacy_stored_evaluation_json_without_summary_is_enriched_on_read(
    experiments_client,
) -> None:
    client, session_factory = experiments_client

    with session_factory() as db:
        legacy_payload = {
            "rows": [
                {"criterion": "Jasność celu", "scores": {"V1": 8.0, "V2": 8.0}, "feedback": {}},
                {"criterion": "Kontekst", "scores": {"V1": 9.0, "V2": 9.0}, "feedback": {}},
            ],
            "disclaimer": "Stary komunikat",
        }
        exp = Experiment(
            user_id=1,
            title="Historyczny eksperyment",
            criteria_json=json.dumps(["Jasność celu", "Kontekst"], ensure_ascii=False),
            evaluation_json=json.dumps(legacy_payload, ensure_ascii=False),
        )
        db.add(exp)
        db.flush()
        db.add(ExperimentVersion(experiment_id=exp.id, label="V1", content="A"))
        db.add(ExperimentVersion(experiment_id=exp.id, label="V2", content="B"))
        db.commit()
        exp_id = exp.id

    resp = client.get(f"/api/experiments/{exp_id}")
    assert resp.status_code == 200
    enriched = json.loads(resp.json()["evaluation_json"])

    assert enriched["summary"]["outcome"] == "tie"
    assert enriched["summary"]["best_variants"] == ["V1", "V2"]
    assert enriched["disclaimer"] == "Stary komunikat"