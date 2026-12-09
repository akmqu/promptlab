from __future__ import annotations

import json
import math
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.main import app
from app.routers.experiments import DEFAULT_CRITERIA, _ExpEvalLLM, _RawExpEvalRow
from app.schemas import ExperimentEvaluateResponse, ExperimentScoreRow
from app.services.evaluation_summary import (
    build_evaluation_summary,
    validate_score_value,
)


# ---------------------------------------------------------------------------
# 1. Walidacja pojedynczych wartości ocen (skala 1..10)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("raw_value", [1, 10, 1.0, 10.0, 5.5, 7.25])
def test_validate_score_value_accepts_valid_range(raw_value: int | float) -> None:
    res = validate_score_value(raw_value)
    assert res.kind == "valid"
    assert res.value is not None


@pytest.mark.parametrize("raw_value", [None, "", "   "])
def test_validate_score_value_classifies_missing(raw_value: str | None) -> None:
    res = validate_score_value(raw_value)
    assert res.kind == "missing"
    assert res.value is None


@pytest.mark.parametrize(
    "raw_value",
    [
        True,
        False,
        "8",
        "9.5",
        0,
        -1,
        0.99,
        10.01,
        11,
        float("nan"),
        float("inf"),
        float("-inf"),
        [],
        {},
    ],
)
def test_validate_score_value_rejects_invalid_types_and_bounds(raw_value: object) -> None:
    res = validate_score_value(raw_value)
    assert res.kind == "invalid"
    assert res.value is None


# ---------------------------------------------------------------------------
# 2. Obliczanie średniej, wyłanianie zwycięzcy i obsługa remisów
# ---------------------------------------------------------------------------


def test_clear_winner_across_three_variants() -> None:
    rows = [
        {"criterion": "Jasność celu", "scores": {"V1": 7.0, "V2": 9.0, "V3": 8.0}},
        {"criterion": "Kontekst", "scores": {"V1": 6.5, "V2": 8.5, "V3": 8.0}},
        {"criterion": "Precyzja instrukcji", "scores": {"V1": 7.5, "V2": 9.5, "V3": 8.5}},
        {"criterion": "Format odpowiedzi", "scores": {"V1": 7.0, "V2": 9.0, "V3": 7.5}},
        {"criterion": "Kompletność", "scores": {"V1": 7.0, "V2": 9.0, "V3": 8.0}},
    ]
    summary = build_evaluation_summary(
        rows,
        expected_variants=["V1", "V2", "V3"],
        expected_criteria=DEFAULT_CRITERIA,
    )

    assert summary.comparison_status == "winner"
    assert summary.is_comparable is True
    assert summary.has_incomplete_data is False
    assert summary.has_invalid_data is False
    assert summary.best_variants == ["V2"]
    assert summary.best_display_score == "9.00"
    assert summary.best_score == pytest.approx(9.0)

    by_id = {v.variant_id: v for v in summary.variants}
    assert by_id["V1"].display_score == "7.00"
    assert by_id["V1"].rank == 3
    assert by_id["V1"].is_best is False

    assert by_id["V2"].display_score == "9.00"
    assert by_id["V2"].rank == 1
    assert by_id["V2"].is_best is True
    assert by_id["V2"].completeness == "complete"

    assert by_id["V3"].display_score == "8.00"
    assert by_id["V3"].rank == 2
    assert by_id["V3"].is_best is False


def test_exact_tie_between_two_variants_does_not_pick_arbitrary_winner() -> None:
    rows = [
        {"criterion": "Jasność celu", "scores": {"V1": 8.0, "V2": 9.0, "V3": 6.0}},
        {"criterion": "Kontekst", "scores": {"V1": 9.0, "V2": 8.0, "V3": 7.0}},
        {"criterion": "Kompletność", "scores": {"V1": 8.5, "V2": 8.5, "V3": 6.5}},
    ]
    summary = build_evaluation_summary(
        rows,
        expected_variants=["V1", "V2", "V3"],
        expected_criteria=["Jasność celu", "Kontekst", "Kompletność"],
    )

    assert summary.comparison_status == "tie"
    assert summary.is_comparable is True
    assert summary.best_variants == ["V1", "V2"]
    assert summary.best_display_score == "8.50"
    assert "Remis (ex aequo)" in summary.message

    by_id = {v.variant_id: v for v in summary.variants}
    assert by_id["V1"].is_best is True
    assert by_id["V2"].is_best is True
    assert by_id["V3"].is_best is False
    assert by_id["V1"].rank == 1
    assert by_id["V2"].rank == 1
    assert by_id["V3"].rank == 3


def test_three_way_tie_marks_all_variants_equally() -> None:
    rows = [
        {"criterion": "Jasność celu", "scores": {"V1": 8.0, "V2": 8.0, "V3": 8.0}},
        {"criterion": "Kontekst", "scores": {"V1": 8.0, "V2": 8.0, "V3": 8.0}},
    ]
    summary = build_evaluation_summary(rows, expected_variants=["V1", "V2", "V3"])

    assert summary.comparison_status == "tie"
    assert summary.best_variants == ["V1", "V2", "V3"]
    assert all(v.is_best for v in summary.variants)
    assert all(v.rank == 1 for v in summary.variants)
    assert "Remis wszystkich ocenianych wariantów" in summary.message


def test_internal_precision_distinguishes_close_means_despite_identical_display_rounding() -> None:
    # V1: (8 + 8 + 9) / 3 = 8.3333... -> display "8.33"
    # V2: (8 + 8 + 9.01) / 3 = 8.3366... -> display "8.34"
    # V1 vs V3: V3 = (8.33 + 8.33 + 8.34) / 3 = 8.3333... (exact tie with V1)
    # V4 = (8.33 + 8.33 + 8.342) / 3 = 8.3340 -> display "8.33", but strictly > V1!
    rows = [
        {"criterion": "C1", "scores": {"V1": 8.0, "V2": 8.33}},
        {"criterion": "C2", "scores": {"V1": 8.0, "V2": 8.33}},
        {"criterion": "C3", "scores": {"V1": 9.0, "V2": 8.342}},
    ]
    summary = build_evaluation_summary(rows, expected_variants=["V1", "V2"])

    by_id = {v.variant_id: v for v in summary.variants}
    assert by_id["V1"].display_score == "8.33"
    assert by_id["V2"].display_score == "8.33"
    assert summary.comparison_status == "winner"
    assert summary.best_variants == ["V2"]


# ---------------------------------------------------------------------------
# 3. Niekompletne dane, brak danych, nieprawidłowe wartości, nieporównywalność
# ---------------------------------------------------------------------------


def test_missing_scores_are_excluded_not_zero_and_equal_partial_subset_is_comparable() -> None:
    rows = [
        {"criterion": "C1", "scores": {"V1": 8.0, "V2": 9.0, "V3": 7.0}},
        {"criterion": "C2", "scores": {"V1": None, "V2": None, "V3": None}},
        {"criterion": "C3", "scores": {"V1": 10.0, "V2": 9.0, "V3": 8.0}},
    ]
    summary = build_evaluation_summary(
        rows,
        expected_variants=["V1", "V2", "V3"],
        expected_criteria=["C1", "C2", "C3"],
    )

    # V1 mean = (8 + 10) / 2 = 9.00 (NOT (8 + 0 + 10) / 3 = 6.00)
    # V2 mean = (9 + 9) / 2 = 9.00 -> exact tie on identical 2/3 criteria subset
    by_id = {v.variant_id: v for v in summary.variants}
    assert by_id["V1"].valid_count == 2
    assert by_id["V1"].missing_count == 1
    assert by_id["V1"].display_score == "9.00"
    assert by_id["V1"].completeness == "partial"

    assert summary.has_incomplete_data is True
    assert summary.has_invalid_data is False
    assert summary.is_comparable is True
    assert summary.comparison_status == "tie"
    assert summary.best_variants == ["V1", "V2"]
    assert "częściowej ewaluacji: 2/3 kryteriów" in summary.message


def test_unequal_completeness_marks_results_incomparable_and_withholds_winner() -> None:
    # V1 has 4/4 criteria with mean 8.50; V2 has only 1/4 criterion with score 10.00.
    rows = [
        {"criterion": "C1", "scores": {"V1": 8.5, "V2": 10.0}},
        {"criterion": "C2", "scores": {"V1": 8.5, "V2": None}},
        {"criterion": "C3", "scores": {"V1": 8.5, "V2": None}},
        {"criterion": "C4", "scores": {"V1": 8.5, "V2": None}},
    ]
    summary = build_evaluation_summary(
        rows,
        expected_variants=["V1", "V2"],
        expected_criteria=["C1", "C2", "C3", "C4"],
    )

    assert summary.comparison_status == "incomparable"
    assert summary.is_comparable is False
    assert summary.best_variants == []
    assert summary.best_score is None
    assert "nie są w pełni porównywalne" in summary.message

    by_id = {v.variant_id: v for v in summary.variants}
    assert by_id["V1"].display_score == "8.50"
    assert by_id["V1"].completeness == "complete"
    assert by_id["V2"].display_score == "10.00"
    assert by_id["V2"].completeness == "partial"
    assert by_id["V1"].is_best is False
    assert by_id["V2"].is_best is False


def test_different_evaluated_criteria_subsets_with_equal_counts_are_incomparable() -> None:
    rows = [
        {"criterion": "C1", "scores": {"V1": 9.0, "V2": None}},
        {"criterion": "C2", "scores": {"V1": None, "V2": 9.5}},
    ]
    summary = build_evaluation_summary(rows, expected_variants=["V1", "V2"])

    assert summary.comparison_status == "incomparable"
    assert summary.is_comparable is False
    assert summary.best_variants == []


def test_invalid_values_are_rejected_and_flagged_without_zero_coercion() -> None:
    rows = [
        {"criterion": "C1", "scores": {"V1": True, "V2": 8.0}},
        {"criterion": "C2", "scores": {"V1": 0, "V2": "9"}},
        {"criterion": "C3", "scores": {"V1": float("nan"), "V2": 12}},
        {"criterion": "C4", "scores": {"V1": 8.0, "V2": 8.0}},
    ]
    summary = build_evaluation_summary(rows, expected_variants=["V1", "V2"])

    by_id = {v.variant_id: v for v in summary.variants}
    assert by_id["V1"].valid_count == 1
    assert by_id["V1"].invalid_count == 3
    assert by_id["V1"].display_score == "8.00"

    assert by_id["V2"].valid_count == 2
    assert by_id["V2"].invalid_count == 2
    assert by_id["V2"].display_score == "8.00"

    assert summary.has_invalid_data is True
    assert summary.comparison_status == "incomparable"
    assert summary.best_variants == []


def test_single_variant_evaluated_does_not_declare_comparison_winner() -> None:
    rows = [
        {"criterion": "C1", "scores": {"V1": 8.5, "V2": None, "V3": None}},
        {"criterion": "C2", "scores": {"V1": 9.5, "V2": None, "V3": None}},
    ]
    summary = build_evaluation_summary(rows, expected_variants=["V1", "V2", "V3"])

    assert summary.comparison_status == "single_variant_only"
    assert summary.is_comparable is False
    assert summary.best_variants == []
    by_id = {v.variant_id: v for v in summary.variants}
    assert by_id["V1"].display_score == "9.00"
    assert by_id["V2"].display_score is None
    assert by_id["V3"].display_score is None


def test_no_data_handles_empty_rows_and_all_nulls_without_zero_division() -> None:
    empty_summary = build_evaluation_summary([], expected_variants=["V1", "V2", "V3"])
    assert empty_summary.comparison_status == "no_data"
    assert empty_summary.best_variants == []
    assert all(v.mean_score is None and v.display_score is None for v in empty_summary.variants)

    all_null_rows = [
        {"criterion": "C1", "scores": {"V1": None, "V2": None, "V3": None}},
    ]
    null_summary = build_evaluation_summary(all_null_rows, expected_variants=["V1", "V2", "V3"])
    assert null_summary.comparison_status == "no_data"
    assert all(v.completeness == "empty" for v in null_summary.variants)


def test_duplicate_criteria_and_mismatched_expected_criteria_flag_incomparable() -> None:
    rows = [
        {"criterion": "Jasność celu", "scores": {"V1": 8.0, "V2": 9.0}},
        {"criterion": "Jasność celu", "scores": {"V1": 8.0, "V2": 9.0}},
    ]
    summary = build_evaluation_summary(
        rows,
        expected_variants=["V1", "V2"],
        expected_criteria=["Jasność celu", "Kontekst"],
    )

    assert summary.has_invalid_data is True
    assert summary.comparison_status == "incomparable"
    assert summary.best_variants == []
    assert any("zduplikowane kryteria" in w for w in summary.warnings)


# ---------------------------------------------------------------------------
# 4. Walidacja schematów Pydantic i integracja endpointów eksperymentów
# ---------------------------------------------------------------------------


def test_pydantic_score_row_sanitizes_booleans_strings_and_nan() -> None:
    row = ExperimentScoreRow.model_validate(
        {
            "criterion": "Jasność celu",
            "scores": {
                "V1": 8.5,
                "V2": True,
                "V3": "9",
                "V4": math.nan,
                "V5": 0,
                "V6": 11,
            },
        }
    )
    assert row.scores["V1"] == 8.5
    assert row.scores["V2"] is None
    assert row.scores["V3"] is None
    assert row.scores["V4"] is None
    assert row.scores["V5"] is None
    assert row.scores["V6"] is None


def test_evaluate_response_auto_builds_summary_when_omitted() -> None:
    resp = ExperimentEvaluateResponse.model_validate(
        {
            "rows": [
                {"criterion": "C1", "scores": {"V1": 7.0, "V2": 9.0}},
                {"criterion": "C2", "scores": {"V1": 8.0, "V2": 9.0}},
            ]
        }
    )
    assert resp.summary is not None
    assert resp.summary.comparison_status == "winner"
    assert resp.summary.best_variants == ["V2"]
    assert resp.summary.best_display_score == "9.00"


def test_api_evaluate_and_update_invalidation_flow() -> None:
    client = TestClient(app, headers={"X-Requested-With": "XMLHttpRequest"})

    reg = client.post(
        "/api/auth/register",
        json={
            "email": "eval_summary_test@example.com",
            "password": "StrongPassword123!",
            "display_name": "Tester Ewaluacji",
        },
    )
    assert reg.status_code in (200, 201)

    create_resp = client.post(
        "/api/experiments",
        json={
            "title": "Test podsumowania wariantów",
            "criteria": ["Jasność celu", "Kontekst"],
            "versions": [
                {"label": "V1", "content": "Krótki prompt testowy"},
                {"label": "V2", "content": "Rozbudowany prompt testowy z kontekstem"},
                {"label": "V3", "content": "Prompt krok po kroku"},
            ],
        },
    )
    assert create_resp.status_code == 201
    exp_id = create_resp.json()["id"]

    mocked_llm_output = _ExpEvalLLM(
        rows=[
            _RawExpEvalRow(
                criterion="Jasność celu",
                scores={"V1": 7.0, "V2": 9.0, "V3": 8.0},
                feedback={"V1": "OK", "V2": "Bardzo jasno", "V3": "Dobrze"},
            ),
            _RawExpEvalRow(
                criterion="Kontekst",
                scores={"V1": 6.0, "V2": 9.0, "V3": 8.0},
                feedback={"V1": "Braki", "V2": "Pełny kontekst", "V3": "Poprawnie"},
            ),
        ]
    )

    with patch(
        "app.routers.experiments.generate_structured",
        new=AsyncMock(return_value=mocked_llm_output),
    ):
        eval_resp = client.post(f"/api/experiments/{exp_id}/evaluate", json={})

    assert eval_resp.status_code == 200
    eval_data = eval_resp.json()
    assert eval_data["summary"]["comparison_status"] == "winner"
    assert eval_data["summary"]["best_variants"] == ["V2"]
    assert eval_data["summary"]["best_display_score"] == "9.00"

    # Odczyt zapisanego eksperymentu musi zawierać pełne podsumowanie
    get_resp = client.get(f"/api/experiments/{exp_id}")
    assert get_resp.status_code == 200
    fetched = get_resp.json()
    assert fetched["evaluation"]["summary"]["best_variants"] == ["V2"]

    # Aktualizacja treści wariantu musi unieważnić poprzednią ewaluację
    update_resp = client.put(
        f"/api/experiments/{exp_id}",
        json={
            "versions": [
                {"label": "V1", "content": "Zmieniony wariant V1"},
                {"label": "V2", "content": "Rozbudowany prompt testowy z kontekstem"},
                {"label": "V3", "content": "Prompt krok po kroku"},
            ]
        },
    )
    assert update_resp.status_code == 200
    updated = update_resp.json()
    assert updated["evaluation_json"] is None
    assert updated["evaluation"] is None