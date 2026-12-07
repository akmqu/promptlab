from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_user_optional
from app.models import PromptSession, PromptVariant, User
from app.schemas import (
    PromptAnalyzeRequest,
    PromptAnalyzeResponse,
    PromptEvaluateRequest,
    PromptEvaluateResponse,
    PromptGenerateRequest,
    PromptGenerateResponse,
    PromptRefineRequest,
    PromptRefineResponse,
    PromptVariantOut,
    ScoreItem,
)
from app.services.gemini import GENERATION_SYSTEM_GUARD, SYSTEM_GUARD, generate_structured
from app.services.prompt_guard import (
    CANONICAL_VARIANT_SPECS,
    build_generation_prompt,
    build_refine_prompt,
    build_repair_prompt,
    ensure_text_completeness,
    ensure_variant_completeness,
    extract_critical_manifest,
    find_missing_identifiers,
    normalize_three_variants,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/prompts", tags=["prompts"])


class _AnalysisLLM(BaseModel):
    summary: str
    issues: list[dict] = Field(default_factory=list)
    missing_context: list[str] = Field(default_factory=list)
    missing_constraints: list[str] = Field(default_factory=list)
    ambiguity: list[str] = Field(default_factory=list)
    expected_format: str | None = None
    hallucination_risks: list[str] = Field(default_factory=list)
    clarifying_questions: list[str] = Field(default_factory=list)


class _VariantsLLM(BaseModel):
    variants: list[PromptVariantOut]


class _RefineLLM(BaseModel):
    content: str


class _EvalLLM(BaseModel):
    scores: list[ScoreItem]


@router.post("/analyze", response_model=PromptAnalyzeResponse)
async def analyze_prompt(payload: PromptAnalyzeRequest) -> PromptAnalyzeResponse:
    task = (
        "Przeanalizuj poniższy prompt użytkownika po polsku. "
        "Wskaż jasność celu, brakujący kontekst, brakujące ograniczenia, niejednoznaczności, "
        "oczekiwany format odpowiedzi i ryzyka halucynacji. "
        "Jeśli prompt zawiera już konkretne pliki, ścieżki, wersje lub wymagania techniczne, "
        "nie zgłaszaj ich jako brakujących — skup się wyłącznie na rzeczywistych lukach lub niejednoznacznościach. "
        "Zwróć maksymalnie 3 konkretne pytania doprecyzowujące.\n\n"
        f"Kategoria: {payload.category or 'brak'}\n"
        f"Kontekst: {payload.context or 'brak'}\n"
        f"Prompt:\n{payload.prompt}"
    )
    raw = await generate_structured(
        user_prompt=task,
        schema=_AnalysisLLM,
        temperature=0.3,
        system_instruction=SYSTEM_GUARD,
    )
    data = PromptAnalyzeResponse.model_validate(
        {
            **raw.model_dump(),
            "issues": [
                {"area": i.get("area", "Ogólne"), "detail": i.get("detail", "")}
                for i in raw.issues
                if isinstance(i, dict)
            ][:6],
            "clarifying_questions": [q for q in raw.clarifying_questions if q.strip()][:3],
        }
    )
    return data


@router.post("/generate", response_model=PromptGenerateResponse)
async def generate_variants(
    payload: PromptGenerateRequest,
    db: Session = Depends(get_db),
    user: User | None = Depends(get_current_user_optional),
) -> PromptGenerateResponse:
    answer_pairs = [
        (a.question, a.answer or "(pominięto)") for a in payload.answers
    ]
    manifest = extract_critical_manifest(
        prompt=payload.prompt,
        context=payload.context,
        answers=answer_pairs,
    )
    task = build_generation_prompt(
        prompt=payload.prompt,
        category=payload.category,
        context=payload.context,
        answers=answer_pairs,
        manifest=manifest,
    )
    raw = await generate_structured(
        user_prompt=task,
        schema=_VariantsLLM,
        temperature=0.25,
        system_instruction=GENERATION_SYSTEM_GUARD,
        max_output_tokens=8192,
    )

    variants = normalize_three_variants(raw.variants)

    # Fill placeholders for any missing canonical styles before running completeness audit
    present_styles = {v.style for v in variants}
    if len(present_styles) < len(CANONICAL_VARIANT_SPECS):
        for style, default_name, default_explanation in CANONICAL_VARIANT_SPECS:
            if style not in present_styles:
                variants.append(
                    PromptVariantOut(
                        name=default_name,
                        style=style,  # type: ignore[arg-type]
                        explanation=default_explanation,
                        content=payload.prompt.strip(),
                    )
                )
        variants = normalize_three_variants(variants)

    # Audit every variant for missing critical identifiers and run targeted repair if needed
    incomplete: list[tuple[PromptVariantOut, list[str]]] = []
    for variant in variants:
        missing = find_missing_identifiers(variant.content, manifest.identifiers)
        if missing:
            incomplete.append((variant, missing))

    if incomplete:
        logger.info(
            "Detected incomplete generated variants (count=%d); running targeted repair pass",
            len(incomplete),
        )
        repair_task = build_repair_prompt(
            original_prompt=payload.prompt,
            category=payload.category,
            context=payload.context,
            answers=answer_pairs,
            manifest=manifest,
            incomplete_variants=incomplete,
        )
        repaired_raw = await generate_structured(
            user_prompt=repair_task,
            schema=_VariantsLLM,
            temperature=0.15,
            system_instruction=GENERATION_SYSTEM_GUARD,
            max_output_tokens=8192,
        )
        repaired_by_style = {
            v.style: v for v in normalize_three_variants(repaired_raw.variants)
        }
        merged: list[PromptVariantOut] = []
        for variant in variants:
            candidate = repaired_by_style.get(variant.style)
            if candidate is not None:
                orig_missing = len(find_missing_identifiers(variant.content, manifest.identifiers))
                cand_missing = len(find_missing_identifiers(candidate.content, manifest.identifiers))
                if cand_missing <= orig_missing and candidate.content.strip():
                    merged.append(candidate)
                    continue
            merged.append(variant)
        variants = normalize_three_variants(merged)

    # Deterministic final guarantee: zero critical identifiers can be lost in any variant
    variants = [
        ensure_variant_completeness(variant, manifest.identifiers)
        for variant in variants
    ]

    session_id = None
    if payload.save and user is not None:
        title = payload.prompt.strip()[:80] or "Sesja promptu"
        session = PromptSession(
            user_id=user.id,
            title=title,
            category=payload.category,
            original_prompt=payload.prompt,
            context=payload.context,
            clarifying_json=json.dumps(
                [a.model_dump() for a in payload.answers], ensure_ascii=False
            ),
        )
        db.add(session)
        db.flush()
        for variant in variants:
            db.add(
                PromptVariant(
                    session_id=session.id,
                    name=variant.name,
                    style=variant.style,
                    explanation=variant.explanation,
                    content=variant.content,
                )
            )
        db.commit()
        db.refresh(session)
        session_id = session.id
    return PromptGenerateResponse(variants=variants, session_id=session_id)


REFINE_INSTRUCTIONS = {
    "skroc": "Skróć prompt stylistycznie (usuń zbędne słowa), ale zachowaj wszystkie wymagania i identyfikatory.",
    "formalny": "Zmień ton promptu na formalny i profesjonalny, bez zmiany celu i bez usuwania szczegółów.",
    "ograniczenia": "Dodaj konkretne, praktyczne ograniczenia (zakres, długość, format, wykluczenia), zachowując wszystkie dotychczasowe detale.",
    "halucynacje": (
        "Dodaj instrukcje ograniczające ryzyko halucynacji: wymagaj źródeł/założeń, "
        "oznaczania niepewności i unikania wymyślonych faktów, bez usuwania dotychczasowych detali."
    ),
}


@router.post("/refine", response_model=PromptRefineResponse)
async def refine_prompt(payload: PromptRefineRequest) -> PromptRefineResponse:
    instruction = REFINE_INSTRUCTIONS[payload.action]
    manifest = extract_critical_manifest(prompt=payload.prompt)
    task = build_refine_prompt(
        prompt=payload.prompt,
        action=payload.action,
        instruction=instruction,
        manifest=manifest,
    )
    raw = await generate_structured(
        user_prompt=task,
        schema=_RefineLLM,
        temperature=0.25,
        system_instruction=GENERATION_SYSTEM_GUARD,
        max_output_tokens=8192,
    )
    refined_content = ensure_text_completeness(raw.content.strip(), manifest.identifiers)
    return PromptRefineResponse(content=refined_content, action=payload.action)


@router.post("/evaluate", response_model=PromptEvaluateResponse)
async def evaluate_prompts(payload: PromptEvaluateRequest) -> PromptEvaluateResponse:
    task = (
        "Oceń oba prompty w skali 1-10 dla kryteriów: "
        "Jasność celu, Kontekst, Precyzja instrukcji, Format odpowiedzi, Kompletność. "
        "W kryterium Kompletność i Precyzja instrukcji sprawdź, czy ulepszony prompt zachował "
        "wszystkie pliki, ścieżki, identyfikatory, ograniczenia i wymagania z oryginału. "
        "Zwróć scores jako listę obiektów z criterion, original, improved, note. "
        "Pamiętaj, że to szacunki modelu.\n\n"
        f"ORYGINAŁ:\n{payload.original_prompt}\n\n"
        f"ULEPSZONY:\n{payload.improved_prompt}"
    )
    raw = await generate_structured(
        user_prompt=task,
        schema=_EvalLLM,
        temperature=0.2,
        system_instruction=SYSTEM_GUARD,
    )
    return PromptEvaluateResponse(scores=raw.scores)