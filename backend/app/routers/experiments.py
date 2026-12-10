from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.database import get_db
from app.deps import get_current_user
from app.models import Experiment, ExperimentVersion, User
from app.schemas import (
    EvaluationSummaryOut,
    ExperimentCreate,
    ExperimentEvaluateRequest,
    ExperimentEvaluateResponse,
    ExperimentOut,
    ExperimentScoreRow,
    ExperimentUpdate,
    MessageOut,
    VariantSummaryOut,
)
from app.services.evaluation_summary import (
    ProcessedExperimentEvaluation,
    evaluate_and_summarize_rows,
)
from app.services.gemini import generate_structured

router = APIRouter(prefix="/experiments", tags=["experiments"])

DEFAULT_CRITERIA = [
    "Jasność celu",
    "Kontekst",
    "Precyzja instrukcji",
    "Format odpowiedzi",
    "Kompletność",
]


class _RawExperimentScoreRow(BaseModel):
    criterion: str
    scores: dict[str, Any] = Field(default_factory=dict)
    feedback: dict[str, Any] = Field(default_factory=dict)


class _ExpEvalLLM(BaseModel):
    rows: list[_RawExperimentScoreRow] = Field(default_factory=list)


def build_experiment_evaluate_response(
    *,
    raw_rows: list[Any],
    expected_criteria: list[str] | None,
    variant_labels: list[str] | None,
    disclaimer: str | None = None,
) -> ExperimentEvaluateResponse:
    processed: ProcessedExperimentEvaluation = evaluate_and_summarize_rows(
        raw_rows=raw_rows,
        expected_criteria=expected_criteria,
        variant_labels=variant_labels,
    )
    rows_out = [
        ExperimentScoreRow(
            criterion=row.criterion,
            scores=row.scores,
            feedback=row.feedback,
        )
        for row in processed.rows
    ]
    summary_out = EvaluationSummaryOut(
        outcome=processed.summary.outcome,
        scoring_direction=processed.summary.scoring_direction,
        scale_min=processed.summary.scale_min,
        scale_max=processed.summary.scale_max,
        aggregation_method=processed.summary.aggregation_method,
        weighted=processed.summary.weighted,
        is_comparable=processed.summary.is_comparable,
        is_complete=processed.summary.is_complete,
        total_criteria_count=processed.summary.total_criteria_count,
        best_variants=processed.summary.best_variants,
        variants=[
            VariantSummaryOut(
                variant_label=v.variant_label,
                average_score=v.average_score,
                exact_numerator=v.exact_numerator,
                exact_denominator=v.exact_denominator,
                available_count=v.available_count,
                total_criteria_count=v.total_criteria_count,
                completeness_ratio=v.completeness_ratio,
                is_complete=v.is_complete,
                has_data=v.has_data,
                evaluated_criteria=v.evaluated_criteria,
                missing_criteria=v.missing_criteria,
                is_best=v.is_best,
                rank=v.rank,
                status_label=v.status_label,
            )
            for v in processed.summary.variants
        ],
        message=processed.summary.message,
        comparability_note=processed.summary.comparability_note,
        warnings=processed.summary.warnings,
    )
    if disclaimer is not None:
        return ExperimentEvaluateResponse(
            rows=rows_out,
            summary=summary_out,
            disclaimer=disclaimer,
        )
    return ExperimentEvaluateResponse(rows=rows_out, summary=summary_out)


def _normalize_stored_evaluation_json(exp: Experiment, criteria: list[str]) -> str | None:
    if not exp.evaluation_json:
        return None
    try:
        parsed = json.loads(exp.evaluation_json)
    except json.JSONDecodeError:
        return exp.evaluation_json

    if not isinstance(parsed, dict) or not isinstance(parsed.get("rows"), list):
        return exp.evaluation_json

    if isinstance(parsed.get("summary"), dict):
        return exp.evaluation_json

    enriched = build_experiment_evaluate_response(
        raw_rows=parsed["rows"],
        expected_criteria=criteria,
        variant_labels=[v.label for v in exp.versions],
        disclaimer=parsed.get("disclaimer") if isinstance(parsed.get("disclaimer"), str) else None,
    )
    return enriched.model_dump_json()


def _to_out(exp: Experiment) -> ExperimentOut:
    criteria = json.loads(exp.criteria_json)
    return ExperimentOut(
        id=exp.id,
        title=exp.title,
        criteria=criteria,
        evaluation_json=_normalize_stored_evaluation_json(exp, criteria),
        created_at=exp.created_at,
        updated_at=exp.updated_at,
        versions=list(exp.versions),
    )


def _get_owned(db: Session, user: User, experiment_id: int) -> Experiment:
    exp = db.scalar(
        select(Experiment)
        .where(Experiment.id == experiment_id, Experiment.user_id == user.id)
        .options(selectinload(Experiment.versions))
    )
    if exp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Eksperyment nie istnieje")
    return exp


@router.get("", response_model=list[ExperimentOut])
def list_experiments(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[ExperimentOut]:
    rows = db.scalars(
        select(Experiment)
        .where(Experiment.user_id == user.id)
        .options(selectinload(Experiment.versions))
        .order_by(Experiment.created_at.desc())
    ).all()
    return [_to_out(r) for r in rows]


@router.post("", response_model=ExperimentOut, status_code=status.HTTP_201_CREATED)
def create_experiment(
    payload: ExperimentCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExperimentOut:
    exp = Experiment(
        user_id=user.id,
        title=payload.title.strip(),
        criteria_json=json.dumps(payload.criteria or DEFAULT_CRITERIA, ensure_ascii=False),
    )
    db.add(exp)
    db.flush()
    for version in payload.versions:
        db.add(
            ExperimentVersion(
                experiment_id=exp.id,
                label=version.label,
                content=version.content,
            )
        )
    db.commit()
    return _to_out(_get_owned(db, user, exp.id))


@router.get("/{experiment_id}", response_model=ExperimentOut)
def get_experiment(
    experiment_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExperimentOut:
    return _to_out(_get_owned(db, user, experiment_id))


@router.put("/{experiment_id}", response_model=ExperimentOut)
def update_experiment(
    experiment_id: int,
    payload: ExperimentUpdate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExperimentOut:
    exp = _get_owned(db, user, experiment_id)
    if payload.title is not None:
        exp.title = payload.title.strip()
    if payload.criteria is not None:
        exp.criteria_json = json.dumps(payload.criteria, ensure_ascii=False)
        exp.evaluation_json = None
    if payload.versions is not None:
        for old in list(exp.versions):
            db.delete(old)
        db.flush()
        for version in payload.versions:
            db.add(
                ExperimentVersion(
                    experiment_id=exp.id,
                    label=version.label,
                    content=version.content,
                )
            )
        exp.evaluation_json = None
    db.commit()
    return _to_out(_get_owned(db, user, experiment_id))


@router.delete("/{experiment_id}", response_model=MessageOut)
def delete_experiment(
    experiment_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MessageOut:
    exp = _get_owned(db, user, experiment_id)
    db.delete(exp)
    db.commit()
    return MessageOut(message="Eksperyment usunięty")


@router.post("/{experiment_id}/evaluate", response_model=ExperimentEvaluateResponse)
async def evaluate_experiment(
    experiment_id: int,
    payload: ExperimentEvaluateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExperimentEvaluateResponse:
    exp = _get_owned(db, user, experiment_id)
    criteria = payload.criteria or json.loads(exp.criteria_json)
    versions_block = "\n\n".join(f"{v.label}:\n{v.content}" for v in exp.versions)
    task = (
        "Porównaj wersje promptów według podanych kryteriów w skali 1-10. "
        "Zwróć rows: lista {criterion, scores: {V1?:number,...}, feedback: {V1?:string,...}}. "
        "To szacunki modelu, nie dowód statystyczny.\n\n"
        f"Kryteria: {', '.join(criteria)}\n\n"
        f"Wersje:\n{versions_block}"
    )
    raw = await generate_structured(user_prompt=task, schema=_ExpEvalLLM, temperature=0.25)
    result = build_experiment_evaluate_response(
        raw_rows=raw.rows,
        expected_criteria=criteria,
        variant_labels=[v.label for v in exp.versions],
    )
    exp.evaluation_json = result.model_dump_json()
    db.commit()
    return result