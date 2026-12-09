from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, ValidationError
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
)
from app.services.evaluation_summary import build_evaluation_summary
from app.services.gemini import generate_structured

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/experiments", tags=["experiments"])

DEFAULT_CRITERIA = [
    "Jasność celu",
    "Kontekst",
    "Precyzja instrukcji",
    "Format odpowiedzi",
    "Kompletność",
]


class _RawExpEvalRow(BaseModel):
    criterion: str
    scores: dict[str, Any] = Field(default_factory=dict)
    feedback: dict[str, Any] = Field(default_factory=dict)


class _ExpEvalLLM(BaseModel):
    rows: list[_RawExpEvalRow] = Field(default_factory=list)


def _parse_stored_evaluation(
    raw_json: str | None,
    *,
    expected_variants: list[str],
    expected_criteria: list[str],
) -> ExperimentEvaluateResponse | None:
    if not raw_json:
        return None
    try:
        parsed = json.loads(raw_json)
        if not isinstance(parsed, dict):
            return None
        raw_rows = parsed.get("rows")
        if not isinstance(raw_rows, list):
            return None
        sanitized_rows = [
            ExperimentScoreRow.model_validate(row)
            for row in raw_rows
            if isinstance(row, dict)
        ]
        stored_summary = parsed.get("summary")
        if isinstance(stored_summary, dict):
            summary_out = EvaluationSummaryOut.model_validate(stored_summary)
        else:
            summary = build_evaluation_summary(
                raw_rows,
                expected_variants=expected_variants,
                expected_criteria=expected_criteria,
            )
            summary_out = EvaluationSummaryOut.model_validate(summary.to_dict())
        disclaimer = parsed.get("disclaimer")
        payload: dict[str, Any] = {
            "rows": sanitized_rows,
            "summary": summary_out,
        }
        if isinstance(disclaimer, str) and disclaimer.strip():
            payload["disclaimer"] = disclaimer
        return ExperimentEvaluateResponse.model_validate(payload)
    except (json.JSONDecodeError, ValidationError, TypeError, ValueError):
        logger.warning("Nie udało się sparsować zapisanego evaluation_json dla eksperymentu.")
        return None


def _to_out(exp: Experiment) -> ExperimentOut:
    criteria = json.loads(exp.criteria_json)
    versions = list(exp.versions)
    expected_variants = [v.label for v in versions]
    evaluation = _parse_stored_evaluation(
        exp.evaluation_json,
        expected_variants=expected_variants,
        expected_criteria=criteria,
    )
    return ExperimentOut(
        id=exp.id,
        title=exp.title,
        criteria=criteria,
        evaluation_json=exp.evaluation_json,
        evaluation=evaluation,
        created_at=exp.created_at,
        updated_at=exp.updated_at,
        versions=versions,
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
    expected_variants = [v.label for v in exp.versions]
    versions_block = "\n\n".join(f"{v.label}:\n{v.content}" for v in exp.versions)
    variants_list = ", ".join(expected_variants)
    task = (
        f"Porównaj wersje promptów ({variants_list}) według WSZYSTKICH podanych kryteriów w skali 1-10 "
        "(1 = bardzo słabo, 10 = wzorowo). "
        f"Zwróć rows: lista obiektów {{criterion, scores: {{{variants_list}}}, feedback: {{{variants_list}}}}}. "
        "Jeśli nie możesz ocenić danego wariantu w kryterium, zwróć null zamiast 0. "
        "To szacunki modelu, nie dowód statystyczny.\n\n"
        f"Kryteria: {', '.join(criteria)}\n\n"
        f"Wersje:\n{versions_block}"
    )
    raw = await generate_structured(user_prompt=task, schema=_ExpEvalLLM, temperature=0.25)

    summary = build_evaluation_summary(
        raw.rows,
        expected_variants=expected_variants,
        expected_criteria=criteria,
    )
    sanitized_rows = [
        ExperimentScoreRow.model_validate(row.model_dump())
        for row in raw.rows
    ]
    result = ExperimentEvaluateResponse(
        rows=sanitized_rows,
        summary=EvaluationSummaryOut.model_validate(summary.to_dict()),
    )
    exp.evaluation_json = result.model_dump_json()
    db.commit()
    return result