from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
import math
from typing import Any, Literal, Mapping, Sequence

MIN_SCORE = Decimal("1")
MAX_SCORE = Decimal("10")
CANONICAL_VARIANT_ORDER: tuple[str, ...] = ("V1", "V2", "V3")

CompletenessStatus = Literal["complete", "partial", "empty"]
ComparisonStatus = Literal[
    "winner",
    "tie",
    "incomparable",
    "single_variant_only",
    "no_data",
]


@dataclass(frozen=True)
class ScoreValidationResult:
    kind: Literal["valid", "missing", "invalid"]
    value: Decimal | None = None
    reason: str | None = None


@dataclass(frozen=True)
class VariantEvaluationSummary:
    variant_id: str
    valid_count: int
    total_criteria: int
    missing_count: int
    invalid_count: int
    mean_score: float | None
    display_score: str | None
    completeness: CompletenessStatus
    is_best: bool
    rank: int | None
    evaluated_criteria: tuple[str, ...] = field(default_factory=tuple)
    status_note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "variant_id": self.variant_id,
            "valid_count": self.valid_count,
            "total_criteria": self.total_criteria,
            "missing_count": self.missing_count,
            "invalid_count": self.invalid_count,
            "mean_score": self.mean_score,
            "display_score": self.display_score,
            "completeness": self.completeness,
            "is_best": self.is_best,
            "rank": self.rank,
            "evaluated_criteria": list(self.evaluated_criteria),
            "status_note": self.status_note,
        }


@dataclass(frozen=True)
class EvaluationSummary:
    scale_min: float
    scale_max: float
    higher_is_better: bool
    uses_weights: bool
    total_criteria: int
    evaluated_criteria_count: int
    comparison_status: ComparisonStatus
    is_comparable: bool
    has_incomplete_data: bool
    has_invalid_data: bool
    best_variants: list[str]
    best_score: float | None
    best_display_score: str | None
    message: str
    variants: list[VariantEvaluationSummary]
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "scale_min": self.scale_min,
            "scale_max": self.scale_max,
            "higher_is_better": self.higher_is_better,
            "uses_weights": self.uses_weights,
            "total_criteria": self.total_criteria,
            "evaluated_criteria_count": self.evaluated_criteria_count,
            "comparison_status": self.comparison_status,
            "is_comparable": self.is_comparable,
            "has_incomplete_data": self.has_incomplete_data,
            "has_invalid_data": self.has_invalid_data,
            "best_variants": list(self.best_variants),
            "best_score": self.best_score,
            "best_display_score": self.best_display_score,
            "message": self.message,
            "variants": [variant.to_dict() for variant in self.variants],
            "warnings": list(self.warnings),
        }


def validate_score_value(raw_value: Any) -> ScoreValidationResult:
    """Validate a single raw criterion score against the 1..10 numeric scale."""
    if raw_value is None:
        return ScoreValidationResult(kind="missing", reason="Brak wartości (null).")

    if isinstance(raw_value, bool):
        return ScoreValidationResult(
            kind="invalid",
            reason="Wartość logiczna (bool) nie jest poprawną oceną liczbową.",
        )

    if isinstance(raw_value, str):
        if not raw_value.strip():
            return ScoreValidationResult(kind="missing", reason="Pusta wartość tekstowa.")
        return ScoreValidationResult(
            kind="invalid",
            reason="Wartość tekstowa nie podlega automatycznej konwersji na ocenę.",
        )

    if isinstance(raw_value, (int, float)):
        numeric_float = float(raw_value)
        if math.isnan(numeric_float) or math.isinf(numeric_float):
            return ScoreValidationResult(
                kind="invalid",
                reason="Wartość NaN lub nieskończoność jest niedozwolona.",
            )
        exact_value = Decimal(str(raw_value))
        if exact_value < MIN_SCORE or exact_value > MAX_SCORE:
            return ScoreValidationResult(
                kind="invalid",
                reason=f"Ocena {raw_value} wykracza poza dopuszczalną skalę 1–10.",
            )
        return ScoreValidationResult(kind="valid", value=exact_value)

    if isinstance(raw_value, Decimal):
        if not raw_value.is_finite():
            return ScoreValidationResult(
                kind="invalid",
                reason="Wartość NaN lub nieskończoność jest niedozwolona.",
            )
        if raw_value < MIN_SCORE or raw_value > MAX_SCORE:
            return ScoreValidationResult(
                kind="invalid",
                reason=f"Ocena {raw_value} wykracza poza dopuszczalną skalę 1–10.",
            )
        return ScoreValidationResult(kind="valid", value=raw_value)

    return ScoreValidationResult(
        kind="invalid",
        reason=f"Nieobsługiwany typ oceny: {type(raw_value).__name__}.",
    )


def _format_decimal_score(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _normalize_criterion_name(name: Any) -> str:
    if not isinstance(name, str):
        return ""
    return " ".join(name.strip().split())


def _extract_row_fields(row: Any) -> tuple[str, Mapping[str, Any]]:
    if isinstance(row, Mapping):
        criterion = _normalize_criterion_name(row.get("criterion"))
        raw_scores = row.get("scores")
    else:
        criterion = _normalize_criterion_name(getattr(row, "criterion", ""))
        raw_scores = getattr(row, "scores", None)

    if isinstance(raw_scores, Mapping):
        return criterion, raw_scores
    return criterion, {}


def _resolve_variant_ids(
    rows_data: list[tuple[str, Mapping[str, Any]]],
    expected_variants: Sequence[str] | None,
) -> tuple[list[str], list[str]]:
    if expected_variants is not None:
        ordered_expected: list[str] = []
        seen_expected: set[str] = set()
        for label in expected_variants:
            cleaned = label.strip()
            if cleaned and cleaned not in seen_expected:
                seen_expected.add(cleaned)
                ordered_expected.append(cleaned)

        unexpected: list[str] = []
        seen_unexpected: set[str] = set()
        for _criterion, scores in rows_data:
            for key in scores:
                if isinstance(key, str):
                    cleaned_key = key.strip()
                    if (
                        cleaned_key
                        and cleaned_key not in seen_expected
                        and cleaned_key not in seen_unexpected
                    ):
                        seen_unexpected.add(cleaned_key)
                        unexpected.append(cleaned_key)
        return ordered_expected, unexpected

    discovered: set[str] = set()
    discovery_order: list[str] = []
    for _criterion, scores in rows_data:
        for key in scores:
            if isinstance(key, str):
                cleaned_key = key.strip()
                if cleaned_key and cleaned_key not in discovered:
                    discovered.add(cleaned_key)
                    discovery_order.append(cleaned_key)

    ordered: list[str] = [v for v in CANONICAL_VARIANT_ORDER if v in discovered]
    for label in discovery_order:
        if label not in ordered:
            ordered.append(label)
    return ordered, []


def _format_variant_list(variant_ids: Sequence[str]) -> str:
    if len(variant_ids) == 1:
        return variant_ids[0]
    if len(variant_ids) == 2:
        return f"{variant_ids[0]} oraz {variant_ids[1]}"
    return ", ".join(variant_ids[:-1]) + f" oraz {variant_ids[-1]}"


def build_evaluation_summary(
    rows: Sequence[Any] | None,
    *,
    expected_variants: Sequence[str] | None = None,
    expected_criteria: Sequence[str] | None = None,
) -> EvaluationSummary:
    """
    Compute a validated, tie-aware, comparability-checked summary for prompt variants.

    Rules enforced:
    - Uses arithmetic mean of valid per-criterion scores in [1, 10] (no weights exist in PromptLab).
    - Never treats None, missing keys, booleans, strings, NaN, Inf, or out-of-range values as 0.
    - Separates missing scores from invalid data errors.
    - Compares exact internal rational/Decimal means, never formatted display strings.
    - Refuses to crown an arbitrary winner on ties, single-variant evaluations, missing data,
      or incomparable variant results (e.g., unequal completeness or mismatched criteria).
    """
    raw_rows = list(rows or [])
    parsed_rows: list[tuple[str, Mapping[str, Any]]] = [
        _extract_row_fields(row) for row in raw_rows
    ]

    variant_ids, unexpected_variants = _resolve_variant_ids(parsed_rows, expected_variants)
    warnings: list[str] = []

    if unexpected_variants:
        warnings.append(
            "Wykryto oceny dla niezdefiniowanych wariantów: "
            f"{', '.join(unexpected_variants)}."
        )

    normalized_expected_criteria: list[str] = []
    seen_expected_criteria: set[str] = set()
    if expected_criteria is not None:
        for item in expected_criteria:
            norm = _normalize_criterion_name(item)
            if norm and norm not in seen_expected_criteria:
                seen_expected_criteria.add(norm)
                normalized_expected_criteria.append(norm)

    row_criteria_names: list[str] = []
    seen_row_criteria: set[str] = set()
    duplicate_criteria: list[str] = []
    empty_criterion_rows = 0

    for criterion, _scores in parsed_rows:
        if not criterion:
            empty_criterion_rows += 1
            continue
        if criterion in seen_row_criteria:
            if criterion not in duplicate_criteria:
                duplicate_criteria.append(criterion)
        else:
            seen_row_criteria.add(criterion)
            row_criteria_names.append(criterion)

    has_duplicate_criteria = bool(duplicate_criteria)
    if has_duplicate_criteria:
        warnings.append(
            "Wykryto zduplikowane kryteria w wynikach ewaluacji: "
            f"{', '.join(duplicate_criteria)}."
        )

    if empty_criterion_rows > 0:
        warnings.append(
            f"Wykryto wiersze ewaluacji bez nazwy kryterium ({empty_criterion_rows})."
        )

    criteria_mismatch = False
    if normalized_expected_criteria and parsed_rows:
        if seen_row_criteria != seen_expected_criteria:
            criteria_mismatch = True
            missing_from_rows = [
                c for c in normalized_expected_criteria if c not in seen_row_criteria
            ]
            extra_in_rows = [
                c for c in row_criteria_names if c not in seen_expected_criteria
            ]
            details: list[str] = []
            if missing_from_rows:
                details.append(f"brakujące kryteria: {', '.join(missing_from_rows)}")
            if extra_in_rows:
                details.append(f"nieoczekiwane kryteria: {', '.join(extra_in_rows)}")
            warnings.append(
                "Zestaw ocenionych kryteriów różni się od zdefiniowanego w eksperymencie"
                + (f" ({'; '.join(details)})." if details else ".")
            )

    if normalized_expected_criteria:
        union_criteria = list(normalized_expected_criteria)
        for c in row_criteria_names:
            if c not in seen_expected_criteria:
                union_criteria.append(c)
        total_criteria = len(union_criteria)
    else:
        total_criteria = len(row_criteria_names)

    valid_sums: dict[str, Decimal] = {vid: Decimal("0") for vid in variant_ids}
    valid_counts: dict[str, int] = {vid: 0 for vid in variant_ids}
    missing_counts: dict[str, int] = {vid: 0 for vid in variant_ids}
    invalid_counts: dict[str, int] = {vid: 0 for vid in variant_ids}
    evaluated_criteria_by_variant: dict[str, list[str]] = {vid: [] for vid in variant_ids}

    for row_index, (criterion, scores) in enumerate(parsed_rows):
        criterion_label = criterion or f"Kryterium #{row_index + 1}"
        for vid in variant_ids:
            if vid not in scores:
                missing_counts[vid] += 1
                continue
            validation = validate_score_value(scores[vid])
            if validation.kind == "valid" and validation.value is not None:
                valid_sums[vid] += validation.value
                valid_counts[vid] += 1
                evaluated_criteria_by_variant[vid].append(criterion_label)
            elif validation.kind == "missing":
                missing_counts[vid] += 1
            else:
                invalid_counts[vid] += 1

    # If expected criteria were omitted entirely from rows, count those missing slots per variant
    if normalized_expected_criteria and parsed_rows:
        missing_criteria_count = sum(
            1 for c in normalized_expected_criteria if c not in seen_row_criteria
        )
        if missing_criteria_count > 0:
            for vid in variant_ids:
                missing_counts[vid] += missing_criteria_count

    exact_means: dict[str, Decimal | None] = {}
    float_means: dict[str, float | None] = {}
    display_means: dict[str, str | None] = {}
    completeness_by_variant: dict[str, CompletenessStatus] = {}

    for vid in variant_ids:
        count = valid_counts[vid]
        if count == 0:
            exact_means[vid] = None
            float_means[vid] = None
            display_means[vid] = None
            completeness_by_variant[vid] = "empty"
        else:
            exact_mean = valid_sums[vid] / Decimal(count)
            exact_means[vid] = exact_mean
            float_means[vid] = float(exact_mean)
            display_means[vid] = _format_decimal_score(exact_mean)
            if (
                total_criteria > 0
                and count == total_criteria
                and invalid_counts[vid] == 0
                and missing_counts[vid] == 0
            ):
                completeness_by_variant[vid] = "complete"
            else:
                completeness_by_variant[vid] = "partial"

    evaluated_variants = [vid for vid in variant_ids if valid_counts[vid] > 0]
    has_invalid_data = (
        any(invalid_counts[vid] > 0 for vid in variant_ids)
        or bool(unexpected_variants)
        or has_duplicate_criteria
        or empty_criterion_rows > 0
    )
    has_incomplete_data = any(
        completeness_by_variant[vid] != "complete" for vid in variant_ids
    )

    if any(invalid_counts[vid] > 0 for vid in variant_ids):
        invalid_details = [
            f"{vid} ({invalid_counts[vid]})"
            for vid in variant_ids
            if invalid_counts[vid] > 0
        ]
        warnings.append(
            "Wykryto nieprawidłowe wartości ocen (wykluczone ze średniej): "
            f"{', '.join(invalid_details)}."
        )

    best_variants: list[str] = []
    best_score: float | None = None
    best_display_score: str | None = None
    ranks: dict[str, int | None] = {vid: None for vid in variant_ids}
    is_comparable = False
    comparison_status: ComparisonStatus
    message: str

    if not parsed_rows or len(evaluated_variants) == 0:
        comparison_status = "no_data"
        message = (
            "Brak wystarczających danych do obliczenia średniej i wskazania najlepszego wariantu."
        )
    elif len(evaluated_variants) == 1:
        only_vid = evaluated_variants[0]
        comparison_status = "single_variant_only"
        if len(variant_ids) <= 1:
            message = (
                f"Oceniono tylko jeden wariant ({only_vid}, średnia {display_means[only_vid]} / 10). "
                "Porównanie wymaga co najmniej dwóch wariantów."
            )
        else:
            message = (
                f"Tylko wariant {only_vid} posiada poprawne oceny (średnia {display_means[only_vid]} / 10) — "
                "pozostałe warianty nie mają ocen, więc nie można rozstrzygnąć porównania."
            )
    else:
        valid_counts_set = {valid_counts[vid] for vid in evaluated_variants}
        criteria_subsets_set = {
            frozenset(evaluated_criteria_by_variant[vid]) for vid in evaluated_variants
        }
        unequal_completeness = len(valid_counts_set) > 1
        different_criteria_subsets = len(criteria_subsets_set) > 1

        if unequal_completeness:
            counts_desc = ", ".join(
                f"{vid}: {valid_counts[vid]}/{total_criteria}" for vid in evaluated_variants
            )
            warnings.append(
                f"Warianty mają różną liczbę poprawnych ocen ({counts_desc})."
            )

        if different_criteria_subsets and not unequal_completeness:
            warnings.append(
                "Oceniane warianty były punktowane według różnych podzbiorów kryteriów."
            )

        if (
            has_invalid_data
            or criteria_mismatch
            or unequal_completeness
            or different_criteria_subsets
        ):
            comparison_status = "incomparable"
            is_comparable = False
            reasons: list[str] = []
            if unequal_completeness:
                reasons.append("warianty mają różny poziom kompletności ocen")
            if different_criteria_subsets or criteria_mismatch:
                reasons.append("warianty nie były oceniane według identycznego zestawu kryteriów")
            if has_invalid_data:
                reasons.append("w danych wykryto nieprawidłowe wartości")
            reason_text = "; ".join(reasons) if reasons else "dane nie są w pełni porównywalne"
            message = (
                "Wyniki nie są w pełni porównywalne ("
                f"{reason_text}), dlatego nie wskazano rozstrzygającego zwycięzcy."
            )
        else:
            is_comparable = True
            # Compare exact Decimal means (higher_is_better = True for PromptLab 1-10 scale)
            sortable: list[tuple[Decimal, str]] = [
                (exact_means[vid], vid)  # type: ignore[misc]
                for vid in evaluated_variants
                if exact_means[vid] is not None
            ]
            sortable.sort(key=lambda item: item[0], reverse=True)

            top_exact = sortable[0][0]
            best_variants = [
                vid for vid in evaluated_variants if exact_means[vid] == top_exact
            ]
            best_score = float(top_exact)
            best_display_score = _format_decimal_score(top_exact)

            # Standard competition ranking (1, 1, 3) based on exact internal values
            prev_score: Decimal | None = None
            current_rank = 0
            for idx, (score_val, vid) in enumerate(sortable, start=1):
                if prev_score is None or score_val != prev_score:
                    current_rank = idx
                    prev_score = score_val
                ranks[vid] = current_rank

            partial_suffix = (
                f" (na podstawie częściowej ewaluacji: {valid_counts[best_variants[0]]}/{total_criteria} kryteriów)"
                if valid_counts[best_variants[0]] < total_criteria
                else ""
            )

            if len(best_variants) > 1:
                comparison_status = "tie"
                if len(best_variants) == len(evaluated_variants):
                    message = (
                        f"Remis wszystkich ocenianych wariantów ({_format_variant_list(best_variants)}) "
                        f"ze średnią oceną {best_display_score} / 10{partial_suffix}."
                    )
                else:
                    message = (
                        f"Remis (ex aequo): warianty {_format_variant_list(best_variants)} "
                        f"uzyskały najwyższą średnią ocenę {best_display_score} / 10{partial_suffix}."
                    )
            else:
                comparison_status = "winner"
                message = (
                    f"Najlepszy wariant: {best_variants[0]} "
                    f"ze średnią oceną {best_display_score} / 10{partial_suffix}."
                )

    variant_summaries: list[VariantEvaluationSummary] = []
    for vid in variant_ids:
        c_status = completeness_by_variant[vid]
        v_count = valid_counts[vid]
        m_count = missing_counts[vid]
        inv_count = invalid_counts[vid]

        if c_status == "empty":
            note = "Brak wystarczających danych do obliczenia średniej."
        elif c_status == "partial":
            parts = [f"Uwzględniono {v_count} z {total_criteria} kryteriów"]
            if m_count > 0:
                parts.append(f"brak ocen: {m_count}")
            if inv_count > 0:
                parts.append(f"wykluczone nieprawidłowe wartości: {inv_count}")
            note = "Ewaluacja niekompletna (" + ", ".join(parts) + ")."
        else:
            note = f"Ewaluacja kompletna ({v_count}/{total_criteria} kryteriów)."

        variant_summaries.append(
            VariantEvaluationSummary(
                variant_id=vid,
                valid_count=v_count,
                total_criteria=total_criteria,
                missing_count=m_count,
                invalid_count=inv_count,
                mean_score=float_means[vid],
                display_score=display_means[vid],
                completeness=c_status,
                is_best=vid in best_variants,
                rank=ranks[vid],
                evaluated_criteria=tuple(evaluated_criteria_by_variant[vid]),
                status_note=note,
            )
        )

    return EvaluationSummary(
        scale_min=float(MIN_SCORE),
        scale_max=float(MAX_SCORE),
        higher_is_better=True,
        uses_weights=False,
        total_criteria=total_criteria,
        evaluated_criteria_count=len(row_criteria_names),
        comparison_status=comparison_status,
        is_comparable=is_comparable,
        has_incomplete_data=has_incomplete_data,
        has_invalid_data=has_invalid_data,
        best_variants=best_variants,
        best_score=best_score,
        best_display_score=best_display_score,
        message=message,
        variants=variant_summaries,
        warnings=warnings,
    )