from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
import math
from typing import Any, Literal

from pydantic import BaseModel

SCORE_MIN: float = 1.0
SCORE_MAX: float = 10.0
CANONICAL_VARIANT_ORDER: tuple[str, ...] = ("V1", "V2", "V3")

SummaryOutcome = Literal[
    "winner",
    "tie",
    "no_data",
    "insufficient_variants",
    "incomparable",
]


@dataclass(frozen=True)
class SanitizedScoreRow:
    criterion: str
    scores: dict[str, float | None]
    feedback: dict[str, str]


@dataclass
class VariantSummaryData:
    variant_label: str
    average_score: float | None
    exact_numerator: int | None
    exact_denominator: int | None
    available_count: int
    total_criteria_count: int
    completeness_ratio: float
    is_complete: bool
    has_data: bool
    evaluated_criteria: list[str]
    missing_criteria: list[str]
    is_best: bool
    rank: int | None
    status_label: str


@dataclass
class EvaluationSummaryData:
    outcome: SummaryOutcome
    scoring_direction: Literal["higher_is_better"]
    scale_min: float
    scale_max: float
    aggregation_method: Literal["arithmetic_mean"]
    weighted: bool
    is_comparable: bool
    is_complete: bool
    total_criteria_count: int
    best_variants: list[str]
    variants: list[VariantSummaryData]
    message: str
    comparability_note: str | None
    warnings: list[str]


@dataclass
class ProcessedExperimentEvaluation:
    rows: list[SanitizedScoreRow]
    summary: EvaluationSummaryData


def validate_score_value(raw_value: Any) -> tuple[float | None, str | None]:
    """Validate a single numeric score on the [1.0, 10.0] scale.

    Returns (valid_float, warning_message).
    - None or empty/whitespace-only string represents a missing score (None, None).
    - Booleans, non-empty strings, NaN, +/-Inf, and values outside [1, 10] are rejected
      with a descriptive warning and never coerced to 0 or fallback numbers.
    """
    if raw_value is None:
        return None, None

    if isinstance(raw_value, str):
        if raw_value.strip() == "":
            return None, None
        return None, f"nieprawidłowa wartość tekstowa '{raw_value}'"

    if isinstance(raw_value, bool):
        return None, f"nieprawidłowa wartość logiczna '{raw_value}'"

    if isinstance(raw_value, (int, float)):
        numeric = float(raw_value)
        if not math.isfinite(numeric):
            return None, f"wartość niefinitywna '{raw_value}'"
        if numeric < SCORE_MIN or numeric > SCORE_MAX:
            return (
                None,
                f"wartość {numeric:g} poza dopuszczalną skalą {SCORE_MIN:g}-{SCORE_MAX:g}",
            )
        return numeric, None

    return None, f"nieobsługiwany typ oceny '{type(raw_value).__name__}'"


def _to_exact_fraction(value: float) -> Fraction:
    """Convert a validated finite float to an exact rational Fraction."""
    return Fraction(str(value))


def _format_score(value: float) -> str:
    return f"{value:.2f}"


def _extract_row_fields(row: Any) -> tuple[str, dict[str, Any], dict[str, Any]] | None:
    if isinstance(row, BaseModel):
        data = row.model_dump()
    elif isinstance(row, Mapping):
        data = dict(row)
    else:
        return None

    raw_criterion = data.get("criterion")
    criterion = raw_criterion.strip() if isinstance(raw_criterion, str) else ""

    raw_scores = data.get("scores")
    scores = dict(raw_scores) if isinstance(raw_scores, Mapping) else {}

    raw_feedback = data.get("feedback")
    feedback = dict(raw_feedback) if isinstance(raw_feedback, Mapping) else {}

    return criterion, scores, feedback


def _ordered_variant_labels(
    variant_labels: Sequence[str] | None,
    extracted_rows: Sequence[tuple[str, dict[str, Any], dict[str, Any]]],
) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []

    if variant_labels is not None:
        cleaned_input = [lbl.strip() for lbl in variant_labels if isinstance(lbl, str) and lbl.strip()]
        for canonical in CANONICAL_VARIANT_ORDER:
            if canonical in cleaned_input and canonical not in seen:
                seen.add(canonical)
                ordered.append(canonical)
        for lbl in cleaned_input:
            if lbl not in seen:
                seen.add(lbl)
                ordered.append(lbl)
        return ordered

    discovered: list[str] = []
    for _criterion, scores, _feedback in extracted_rows:
        for key in scores:
            if isinstance(key, str) and key.strip() and key.strip() not in discovered:
                discovered.append(key.strip())

    for canonical in CANONICAL_VARIANT_ORDER:
        if canonical in discovered and canonical not in seen:
            seen.add(canonical)
            ordered.append(canonical)
    for lbl in sorted(discovered):
        if lbl not in seen:
            seen.add(lbl)
            ordered.append(lbl)
    return ordered


def _deduplicate_criteria(criteria: Sequence[str]) -> list[str]:
    result: list[str] = []
    seen_lower: set[str] = set()
    for item in criteria:
        if not isinstance(item, str):
            continue
        cleaned = item.strip()
        if not cleaned:
            continue
        key = cleaned.lower()
        if key not in seen_lower:
            seen_lower.add(key)
            result.append(cleaned)
    return result


def evaluate_and_summarize_rows(
    *,
    raw_rows: Sequence[Any],
    expected_criteria: Sequence[str] | None = None,
    variant_labels: Sequence[str] | None = None,
) -> ProcessedExperimentEvaluation:
    """Validate per-criterion scores and compute exact, comparable variant summaries."""
    warnings: list[str] = []
    extracted_rows: list[tuple[str, dict[str, Any], dict[str, Any]]] = []

    for idx, raw_row in enumerate(raw_rows):
        parsed = _extract_row_fields(raw_row)
        if parsed is None:
            warnings.append(f"Pominięto nieprawidłowy wiersz ewaluacji nr {idx + 1}.")
            continue
        extracted_rows.append(parsed)

    labels = _ordered_variant_labels(variant_labels, extracted_rows)
    known_labels_set = set(labels)

    has_explicit_criteria = expected_criteria is not None
    canonical_criteria: list[str] = (
        _deduplicate_criteria(expected_criteria) if expected_criteria is not None else []
    )
    canonical_by_lower: dict[str, str] = {c.lower(): c for c in canonical_criteria}

    rows_by_criterion: dict[str, SanitizedScoreRow] = {}
    seen_criteria_lower: set[str] = set()

    for criterion, raw_scores, raw_feedback in extracted_rows:
        if not criterion:
            warnings.append("Pominięto wiersz ewaluacji bez nazwy kryterium.")
            continue

        crit_lower = criterion.lower()
        if crit_lower in seen_criteria_lower:
            warnings.append(
                f"Zduplikowane kryterium '{criterion}' zostało pominięte, aby uniknąć podwójnego liczenia."
            )
            continue

        if has_explicit_criteria:
            if crit_lower not in canonical_by_lower:
                warnings.append(
                    f"Nieoczekiwane kryterium '{criterion}' spoza zdefiniowanego zestawu zostało wykluczone."
                )
                continue
            canonical_name = canonical_by_lower[crit_lower]
        else:
            canonical_name = criterion
            canonical_criteria.append(canonical_name)
            canonical_by_lower[crit_lower] = canonical_name

        seen_criteria_lower.add(crit_lower)

        sanitized_scores: dict[str, float | None] = {lbl: None for lbl in labels}
        for raw_key, raw_val in raw_scores.items():
            key = raw_key.strip() if isinstance(raw_key, str) else str(raw_key)
            if key not in known_labels_set:
                warnings.append(
                    f"Ignorowano ocenę dla nieznanego wariantu '{key}' w kryterium '{canonical_name}'."
                )
                continue
            valid_val, val_warning = validate_score_value(raw_val)
            if val_warning is not None:
                warnings.append(
                    f"Wykluczono ocenę dla {key} w kryterium '{canonical_name}': {val_warning}."
                )
            sanitized_scores[key] = valid_val

        sanitized_feedback: dict[str, str] = {}
        for raw_key, fb_val in raw_feedback.items():
            key = raw_key.strip() if isinstance(raw_key, str) else str(raw_key)
            if key in known_labels_set and isinstance(fb_val, str) and fb_val.strip():
                sanitized_feedback[key] = fb_val.strip()

        rows_by_criterion[canonical_name] = SanitizedScoreRow(
            criterion=canonical_name,
            scores=sanitized_scores,
            feedback=sanitized_feedback,
        )

    sanitized_rows: list[SanitizedScoreRow] = []
    for crit_name in canonical_criteria:
        existing_row = rows_by_criterion.get(crit_name)
        if existing_row is not None:
            sanitized_rows.append(existing_row)
        else:
            if extracted_rows:
                warnings.append(
                    f"Brak wiersza wyników dla kryterium '{crit_name}' — potraktowano jako brak oceny."
                )
            sanitized_rows.append(
                SanitizedScoreRow(
                    criterion=crit_name,
                    scores={lbl: None for lbl in labels},
                    feedback={},
                )
            )

    total_criteria = len(canonical_criteria)
    variant_summaries: list[VariantSummaryData] = []
    exact_averages: dict[str, Fraction] = {}

    for lbl in labels:
        evaluated_criteria: list[str] = []
        missing_criteria: list[str] = []
        valid_fractions: list[Fraction] = []

        for row in sanitized_rows:
            score_val = row.scores.get(lbl)
            if score_val is not None:
                evaluated_criteria.append(row.criterion)
                valid_fractions.append(_to_exact_fraction(score_val))
            else:
                missing_criteria.append(row.criterion)

        available_count = len(valid_fractions)
        has_data = available_count > 0
        is_complete = total_criteria > 0 and available_count == total_criteria
        completeness_ratio = (
            round(available_count / total_criteria, 4) if total_criteria > 0 else 0.0
        )

        if has_data:
            exact_sum = sum(valid_fractions, Fraction(0, 1))
            exact_avg = exact_sum / available_count
            exact_averages[lbl] = exact_avg
            average_score = round(float(exact_avg), 2)
            exact_num: int | None = exact_avg.numerator
            exact_den: int | None = exact_avg.denominator
        else:
            average_score = None
            exact_num = None
            exact_den = None

        variant_summaries.append(
            VariantSummaryData(
                variant_label=lbl,
                average_score=average_score,
                exact_numerator=exact_num,
                exact_denominator=exact_den,
                available_count=available_count,
                total_criteria_count=total_criteria,
                completeness_ratio=completeness_ratio,
                is_complete=is_complete,
                has_data=has_data,
                evaluated_criteria=evaluated_criteria,
                missing_criteria=missing_criteria,
                is_best=False,
                rank=None,
                status_label="Brak ocen",
            )
        )

    evaluated_variants = [v for v in variant_summaries if v.has_data]
    all_variants_complete = (
        len(variant_summaries) > 0
        and total_criteria > 0
        and all(v.is_complete for v in variant_summaries)
    )

    if len(evaluated_variants) == 0:
        return ProcessedExperimentEvaluation(
            rows=sanitized_rows,
            summary=EvaluationSummaryData(
                outcome="no_data",
                scoring_direction="higher_is_better",
                scale_min=SCORE_MIN,
                scale_max=SCORE_MAX,
                aggregation_method="arithmetic_mean",
                weighted=False,
                is_comparable=False,
                is_complete=False,
                total_criteria_count=total_criteria,
                best_variants=[],
                variants=variant_summaries,
                message="Brak wystarczających danych do obliczenia średniej i wskazania najlepszego wariantu.",
                comparability_note=None,
                warnings=warnings,
            ),
        )

    if len(evaluated_variants) == 1:
        sole = evaluated_variants[0]
        sole.status_label = (
            "Jedyny oceniony wariant"
            if sole.is_complete
            else f"Jedyny oceniony wariant ({sole.available_count}/{sole.total_criteria_count})"
        )
        avg_text = _format_score(sole.average_score) if sole.average_score is not None else "—"
        return ProcessedExperimentEvaluation(
            rows=sanitized_rows,
            summary=EvaluationSummaryData(
                outcome="insufficient_variants",
                scoring_direction="higher_is_better",
                scale_min=SCORE_MIN,
                scale_max=SCORE_MAX,
                aggregation_method="arithmetic_mean",
                weighted=False,
                is_comparable=False,
                is_complete=False,
                total_criteria_count=total_criteria,
                best_variants=[],
                variants=variant_summaries,
                message=(
                    f"Oceniono tylko jeden wariant ({sole.variant_label}: średnia {avg_text} / 10 "
                    f"z {sole.available_count}/{sole.total_criteria_count} kryteriów) — "
                    "brak innych ocenionych wariantów do porównania."
                ),
                comparability_note=(
                    "Do wskazania najlepszego wariantu potrzebne są co najmniej dwa warianty z dostępnymi ocenami."
                ),
                warnings=warnings,
            ),
        )

    evaluated_criteria_sets = {frozenset(v.evaluated_criteria) for v in evaluated_variants}
    if len(evaluated_criteria_sets) > 1:
        completeness_parts = [
            f"{v.variant_label}: {v.available_count}/{v.total_criteria_count}"
            for v in variant_summaries
        ]
        for v in evaluated_variants:
            v.status_label = (
                f"Wynik kompletny ({v.available_count}/{v.total_criteria_count})"
                if v.is_complete
                else f"Wynik częściowy ({v.available_count}/{v.total_criteria_count})"
            )

        return ProcessedExperimentEvaluation(
            rows=sanitized_rows,
            summary=EvaluationSummaryData(
                outcome="incomparable",
                scoring_direction="higher_is_better",
                scale_min=SCORE_MIN,
                scale_max=SCORE_MAX,
                aggregation_method="arithmetic_mean",
                weighted=False,
                is_comparable=False,
                is_complete=False,
                total_criteria_count=total_criteria,
                best_variants=[],
                variants=variant_summaries,
                message=(
                    "Wyniki ewaluacji nie są w pełni porównywalne między wariantami — "
                    "nie wskazano rozstrzygającego zwycięzcy."
                ),
                comparability_note=(
                    "Warianty posiadają oceny dla różnej liczby lub różnych zestawów kryteriów "
                    f"({', '.join(completeness_parts)}). Wyższa średnia oparta na niepełnym zestawie "
                    "kryteriów nie stanowi rzetelnego rozstrzygnięcia."
                ),
                warnings=warnings,
            ),
        )

    # All evaluated variants share the exact same non-empty set of evaluated criteria.
    sorted_evaluated = sorted(
        evaluated_variants,
        key=lambda v: (
            -exact_averages[v.variant_label],
            labels.index(v.variant_label),
        ),
    )

    current_rank = 1
    prev_fraction: Fraction | None = None
    for idx, item in enumerate(sorted_evaluated):
        frac = exact_averages[item.variant_label]
        if prev_fraction is not None and frac < prev_fraction:
            current_rank = idx + 1
        item.rank = current_rank
        prev_fraction = frac

    top_fraction = exact_averages[sorted_evaluated[0].variant_label]
    winners = [
        v
        for v in variant_summaries
        if v.has_data and exact_averages[v.variant_label] == top_fraction
    ]
    best_labels = [w.variant_label for w in winners]

    partial_evaluated = not all(v.is_complete for v in evaluated_variants)
    unrated_labels = [v.variant_label for v in variant_summaries if not v.has_data]

    notes: list[str] = []
    if partial_evaluated:
        sample = evaluated_variants[0]
        notes.append(
            f"Ewaluacja jest częściowa: wszystkie porównane warianty oceniono na tym samym "
            f"podzbiorze {sample.available_count}/{sample.total_criteria_count} kryteriów."
        )
    if unrated_labels:
        notes.append(
            f"Warianty bez dostępnych ocen (wyłączone z rankingu): {', '.join(unrated_labels)}."
        )
    comparability_note = " ".join(notes) if notes else None

    if len(winners) >= 2:
        for w in winners:
            w.is_best = True
            w.status_label = "Najlepszy wariant (remis)"
        for v in evaluated_variants:
            if not v.is_best:
                v.status_label = (
                    "Oceniony"
                    if v.is_complete
                    else f"Wynik częściowy ({v.available_count}/{v.total_criteria_count})"
                )

        if len(best_labels) == 2:
            winners_phrase = f"{best_labels[0]} i {best_labels[1]}"
        else:
            winners_phrase = ", ".join(best_labels)

        top_avg_text = _format_score(winners[0].average_score or 0.0)
        sample_count = winners[0].available_count
        sample_total = winners[0].total_criteria_count
        message = (
            f"Remis ex aequo: warianty {winners_phrase} uzyskały identyczną najwyższą "
            f"średnią ocenę {top_avg_text} / 10 ({sample_count}/{sample_total} kryteriów)."
        )
        return ProcessedExperimentEvaluation(
            rows=sanitized_rows,
            summary=EvaluationSummaryData(
                outcome="tie",
                scoring_direction="higher_is_better",
                scale_min=SCORE_MIN,
                scale_max=SCORE_MAX,
                aggregation_method="arithmetic_mean",
                weighted=False,
                is_comparable=True,
                is_complete=all_variants_complete,
                total_criteria_count=total_criteria,
                best_variants=best_labels,
                variants=variant_summaries,
                message=message,
                comparability_note=comparability_note,
                warnings=warnings,
            ),
        )

    winner = winners[0]
    winner.is_best = True
    winner.status_label = (
        "Najlepszy wariant"
        if not partial_evaluated
        else f"Najlepszy wariant (częściowe: {winner.available_count}/{winner.total_criteria_count})"
    )
    for v in evaluated_variants:
        if not v.is_best:
            v.status_label = (
                "Oceniony"
                if v.is_complete
                else f"Wynik częściowy ({v.available_count}/{v.total_criteria_count})"
            )

    winner_avg_text = _format_score(winner.average_score or 0.0)
    message = (
        f"Najlepszy wariant: {winner.variant_label} ze średnią oceną {winner_avg_text} / 10 "
        f"({winner.available_count}/{winner.total_criteria_count} kryteriów)."
    )

    return ProcessedExperimentEvaluation(
        rows=sanitized_rows,
        summary=EvaluationSummaryData(
            outcome="winner",
            scoring_direction="higher_is_better",
            scale_min=SCORE_MIN,
            scale_max=SCORE_MAX,
            aggregation_method="arithmetic_mean",
            weighted=False,
            is_comparable=True,
            is_complete=all_variants_complete,
            total_criteria_count=total_criteria,
            best_variants=best_labels,
            variants=variant_summaries,
            message=message,
            comparability_note=comparability_note,
            warnings=warnings,
        ),
    )