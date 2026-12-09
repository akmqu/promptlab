from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator

from app.security import validate_password_policy
from app.services.evaluation_summary import build_evaluation_summary, validate_score_value


class MessageOut(BaseModel):
    message: str


class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    display_name: str = Field(min_length=2, max_length=120)

    @field_validator("display_name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Nazwa jest zbyt krótka")
        return cleaned

    @model_validator(mode="after")
    def validate_password(self) -> UserCreate:
        validate_password_policy(self.password, email=str(self.email))
        return self


class UserLogin(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class UserOut(BaseModel):
    id: int
    email: EmailStr
    display_name: str
    email_verified: bool
    email_verified_at: datetime | None = None
    password_changed_at: datetime | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)
    confirm_password: str = Field(min_length=8, max_length=128)

    @model_validator(mode="after")
    def validate_passwords(self) -> PasswordChangeRequest:
        if self.new_password != self.confirm_password:
            raise ValueError("Nowe hasło i jego potwierdzenie muszą być identyczne.")
        if self.current_password == self.new_password:
            raise ValueError("Nowe hasło musi różnić się od aktualnego hasła.")
        validate_password_policy(self.new_password)
        return self


class PasswordChangeResponse(BaseModel):
    message: str
    user: UserOut


class AccountDeleteRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)


class EmailVerifyRequest(BaseModel):
    token: str = Field(min_length=16, max_length=256)

    @field_validator("token")
    @classmethod
    def clean_token(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 16:
            raise ValueError("Token weryfikacyjny jest nieprawidłowy.")
        return cleaned


class EmailVerifyResponse(BaseModel):
    message: str
    email_verified: bool
    email_verified_at: datetime | None = None


class ResendVerificationRequest(BaseModel):
    email: EmailStr | None = None


class ResendVerificationResponse(BaseModel):
    message: str
    sent: bool
    already_verified: bool = False
    cooldown_seconds: int = 0


class PromptAnalyzeRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=12000)
    category: str | None = Field(default=None, max_length=80)
    context: str | None = Field(default=None, max_length=4000)

    @field_validator("prompt", "context", "category")
    @classmethod
    def strip_optional(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class AnalysisIssue(BaseModel):
    area: str
    detail: str


class PromptAnalyzeResponse(BaseModel):
    summary: str
    issues: list[AnalysisIssue]
    missing_context: list[str]
    missing_constraints: list[str]
    ambiguity: list[str]
    expected_format: str | None = None
    hallucination_risks: list[str]
    clarifying_questions: list[str] = Field(max_length=3)


class ClarifyingAnswer(BaseModel):
    question: str = Field(min_length=1, max_length=300)
    answer: str = Field(default="", max_length=2000)


class PromptGenerateRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=12000)
    category: str | None = Field(default=None, max_length=80)
    context: str | None = Field(default=None, max_length=4000)
    answers: list[ClarifyingAnswer] = Field(default_factory=list, max_length=3)
    save: bool = False


class PromptVariantOut(BaseModel):
    name: str
    style: Literal["krotki", "rozbudowany", "krok_po_kroku"]
    explanation: str
    content: str


class PromptGenerateResponse(BaseModel):
    variants: list[PromptVariantOut]
    session_id: int | None = None


class PromptRefineRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=24000)
    action: Literal["skroc", "formalny", "ograniczenia", "halucynacje"]


class PromptRefineResponse(BaseModel):
    content: str
    action: str


class PromptEvaluateRequest(BaseModel):
    original_prompt: str = Field(min_length=1, max_length=12000)
    improved_prompt: str = Field(min_length=1, max_length=24000)


class ScoreItem(BaseModel):
    criterion: str
    original: float = Field(ge=1, le=10)
    improved: float = Field(ge=1, le=10)
    note: str | None = None


class PromptEvaluateResponse(BaseModel):
    scores: list[ScoreItem]
    disclaimer: str = (
        "Oceny są szacunkami modelu AI, nie obiektywnymi pomiarami i mogą się różnić między uruchomieniami."
    )


class ExampleOut(BaseModel):
    id: str
    title: str
    category: str
    weak_prompt: str
    description: str


class SessionVariantOut(BaseModel):
    id: int
    name: str
    style: str
    explanation: str
    content: str

    model_config = {"from_attributes": True}


class SessionCreate(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    category: str | None = Field(default=None, max_length=80)
    original_prompt: str = Field(min_length=1, max_length=12000)
    context: str | None = Field(default=None, max_length=4000)
    analysis_json: str | None = None
    clarifying_json: str | None = None
    evaluation_json: str | None = None
    variants: list[PromptVariantOut] = Field(default_factory=list)
    selected_variant_index: int | None = None


class SessionUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    selected_variant_id: int | None = None
    evaluation_json: str | None = None
    clarifying_json: str | None = None


class SessionOut(BaseModel):
    id: int
    title: str
    category: str | None
    original_prompt: str
    context: str | None
    analysis_json: str | None
    clarifying_json: str | None
    evaluation_json: str | None
    selected_variant_id: int | None
    created_at: datetime
    updated_at: datetime
    variants: list[SessionVariantOut]

    model_config = {"from_attributes": True}


class SessionSummaryOut(BaseModel):
    id: int
    title: str
    category: str | None
    original_prompt: str
    created_at: datetime

    model_config = {"from_attributes": True}


class ExperimentVersionIn(BaseModel):
    label: Literal["V1", "V2", "V3"]
    content: str = Field(min_length=1, max_length=24000)


class ExperimentCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    criteria: list[str] = Field(min_length=1, max_length=8)
    versions: list[ExperimentVersionIn] = Field(min_length=1, max_length=3)


class ExperimentUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    criteria: list[str] | None = Field(default=None, max_length=8)
    versions: list[ExperimentVersionIn] | None = Field(default=None, max_length=3)


class ExperimentVersionOut(BaseModel):
    id: int
    label: str
    content: str

    model_config = {"from_attributes": True}


class ExperimentScoreRow(BaseModel):
    criterion: str
    scores: dict[str, float | None] = Field(default_factory=dict)
    feedback: dict[str, str] = Field(default_factory=dict)

    @field_validator("scores", mode="before")
    @classmethod
    def sanitize_scores(cls, value: Any) -> dict[str, float | None]:
        if not isinstance(value, Mapping):
            raise ValueError("Pole scores musi być obiektem mapującym wariant na ocenę.")
        cleaned: dict[str, float | None] = {}
        for key, raw_val in value.items():
            if not isinstance(key, str) or not key.strip():
                continue
            validation = validate_score_value(raw_val)
            if validation.kind == "valid" and validation.value is not None:
                cleaned[key.strip()] = float(validation.value)
            else:
                cleaned[key.strip()] = None
        return cleaned

    @field_validator("feedback", mode="before")
    @classmethod
    def sanitize_feedback(cls, value: Any) -> dict[str, str]:
        if value is None:
            return {}
        if not isinstance(value, Mapping):
            raise ValueError("Pole feedback musi być obiektem tekstowym.")
        cleaned: dict[str, str] = {}
        for key, raw_val in value.items():
            if isinstance(key, str) and key.strip() and isinstance(raw_val, str):
                cleaned[key.strip()] = raw_val
        return cleaned


class VariantEvaluationSummaryOut(BaseModel):
    variant_id: str
    valid_count: int
    total_criteria: int
    missing_count: int
    invalid_count: int
    mean_score: float | None = None
    display_score: str | None = None
    completeness: Literal["complete", "partial", "empty"]
    is_best: bool
    rank: int | None = None
    evaluated_criteria: list[str] = Field(default_factory=list)
    status_note: str | None = None


class EvaluationSummaryOut(BaseModel):
    scale_min: float
    scale_max: float
    higher_is_better: bool
    uses_weights: bool
    total_criteria: int
    evaluated_criteria_count: int
    comparison_status: Literal[
        "winner",
        "tie",
        "incomparable",
        "single_variant_only",
        "no_data",
    ]
    is_comparable: bool
    has_incomplete_data: bool
    has_invalid_data: bool
    best_variants: list[str] = Field(default_factory=list)
    best_score: float | None = None
    best_display_score: str | None = None
    message: str
    variants: list[VariantEvaluationSummaryOut] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ExperimentEvaluateResponse(BaseModel):
    rows: list[ExperimentScoreRow]
    summary: EvaluationSummaryOut | None = None
    disclaimer: str = (
        "Oceny są szacunkami modelu AI i mogą się różnić między uruchomieniami. "
        "Nie stanowią dowodu statystycznej przewagi."
    )

    @model_validator(mode="after")
    def ensure_summary(self) -> ExperimentEvaluateResponse:
        if self.summary is None:
            computed = build_evaluation_summary(self.rows)
            self.summary = EvaluationSummaryOut.model_validate(computed.to_dict())
        return self


class ExperimentOut(BaseModel):
    id: int
    title: str
    criteria: list[str]
    evaluation_json: str | None
    evaluation: ExperimentEvaluateResponse | None = None
    created_at: datetime
    updated_at: datetime
    versions: list[ExperimentVersionOut]


class ExperimentEvaluateRequest(BaseModel):
    criteria: list[str] | None = Field(default=None, max_length=8)