# Project structure: promptlab

Generated: 2026-12-10T14:43:56.566834

## 1. Project overview

Projekt składa się z backendu Python/FastAPI oraz frontendu Next.js/TypeScript.

## 2. Directory tree

```text
promptlab/
.github/
    workflows/
        azure-deploy.yml
backend/
    .env.example
    app/
        __init__.py
        config.py
        database.py
        deps.py
        main.py
        models.py
        routers/
            __init__.py
            auth.py
            examples.py
            experiments.py
            history.py
            prompts.py
        schemas.py
        security.py
        services/
            __init__.py
            email.py
            evaluation_summary.py
            examples.py
            gemini.py
            prompt_guard.py
    requirements.txt
    tests/
        test_account_security.py
        test_auth_and_ownership.py
        test_evaluation_summary.py
        test_gemini_retry.py
        test_prompt_completeness.py
frontend/
    .env.example
    .gitignore
    app/
        globals.css
        layout.tsx
        page.tsx
        reset-password/
            page.tsx
        verify-email/
            page.tsx
    components/
        ui/
            button.tsx
    components.json
    lib/
        api.ts
        utils.ts
    next-env.d.ts
    next.config.mjs
    package.json
    postcss.config.mjs
    public/
        icon.svg
        placeholder-logo.svg
        placeholder.svg
    tsconfig.json
.gitignore
export_for_gemini.py
README.md
```

## 3. Architecture diagram

```mermaid
flowchart TB
    ROOT["Projekt"]

    ROOT --> BE["Backend - Python / FastAPI"]
    ROOT --> FE["Frontend - Next.js / TypeScript"]

    BE --> APP["backend/app"]
    BE --> TESTS["backend/tests"]

    APP --> ROUTERS["routers"]
    APP --> SERVICES["services"]
    APP --> MODELS["models.py"]
    APP --> DB["database.py"]
    APP --> MAIN["main.py"]
    APP --> CONFIG["config.py"]
    APP --> SECURITY["security.py"]

    FE --> FAPP["frontend/app"]
    FE --> COMPONENTS["frontend/components"]
    FE --> LIB["frontend/lib"]
    FE --> PUBLIC["frontend/public"]

    FAPP --> PAGES["page.tsx / layout.tsx"]
    LIB --> API["api.ts / utils.ts"]
```

## 4. Included files

- `.github/workflows/azure-deploy.yml`
- `.gitignore`
- `backend/.env.example`
- `backend/app/__init__.py`
- `backend/app/config.py`
- `backend/app/database.py`
- `backend/app/deps.py`
- `backend/app/main.py`
- `backend/app/models.py`
- `backend/app/routers/__init__.py`
- `backend/app/routers/auth.py`
- `backend/app/routers/examples.py`
- `backend/app/routers/experiments.py`
- `backend/app/routers/history.py`
- `backend/app/routers/prompts.py`
- `backend/app/schemas.py`
- `backend/app/security.py`
- `backend/app/services/__init__.py`
- `backend/app/services/email.py`
- `backend/app/services/evaluation_summary.py`
- `backend/app/services/examples.py`
- `backend/app/services/gemini.py`
- `backend/app/services/prompt_guard.py`
- `backend/requirements.txt`
- `backend/tests/test_account_security.py`
- `backend/tests/test_auth_and_ownership.py`
- `backend/tests/test_evaluation_summary.py`
- `backend/tests/test_gemini_retry.py`
- `backend/tests/test_prompt_completeness.py`
- `export_for_gemini.py`
- `frontend/.env.example`
- `frontend/.gitignore`
- `frontend/app/globals.css`
- `frontend/app/layout.tsx`
- `frontend/app/page.tsx`
- `frontend/app/reset-password/page.tsx`
- `frontend/app/verify-email/page.tsx`
- `frontend/components.json`
- `frontend/components/ui/button.tsx`
- `frontend/lib/api.ts`
- `frontend/lib/utils.ts`
- `frontend/next-env.d.ts`
- `frontend/next.config.mjs`
- `frontend/package.json`
- `frontend/postcss.config.mjs`
- `frontend/public/icon.svg`
- `frontend/public/placeholder-logo.svg`
- `frontend/public/placeholder.svg`
- `frontend/tsconfig.json`
- `README.md`

## 5. Export summary

- Files discovered: 50
- Files included in code export: 50
- Files skipped: 0

## 6. Skipped files

No skipped files.