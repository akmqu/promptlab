from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.schemas import PromptVariantOut

CANONICAL_VARIANT_SPECS: tuple[tuple[str, str, str], ...] = (
    (
        "krotki",
        "Krótki",
        "Zwięzły, bezpośredni wariant bez wypełniaczy, zachowujący 100% nazw plików, ścieżek, identyfikatorów, ograniczeń i wymagań.",
    ),
    (
        "rozbudowany",
        "Rozbudowany",
        "Pełna specyfikacja z podziałem na sekcje (rola, kontekst, zadanie, pliki, wymagania, ograniczenia, kryteria akceptacji, format).",
    ),
    (
        "krok_po_kroku",
        "Krok po kroku",
        "Uporządkowany plan realizacji krok po kroku z jawnym odwołaniem do każdego pliku, funkcji, klasy, wersji i kryterium.",
    ),
)

_FENCED_CODE_RE = re.compile(r"```[\s\S]*?```")
_INLINE_BACKTICK_RE = re.compile(r"(?<!`)`([^`\n]{1,160})`(?!`)")
_URL_RE = re.compile(r"https?://[^\s<>\"'`)]+")

_KNOWN_EXTENSIONS = (
    "py|pyi|pyx|js|jsx|ts|tsx|mjs|cjs|json|yaml|yml|toml|ini|cfg|conf|env|"
    "md|mdx|rst|txt|csv|tsv|sql|db|sqlite|sqlite3|html|htm|css|scss|sass|less|"
    "xml|svg|png|jpg|jpeg|webp|pdf|docx|xlsx|sh|bash|zsh|ps1|bat|cmd|"
    "go|rs|java|kt|kts|scala|c|h|cpp|hpp|cs|rb|php|swift|dart|lua|r|jl|"
    "tf|hcl|proto|graphql|gql|lock|log|example|sample|template"
)

_FILENAME_RE = re.compile(
    rf"(?<![A-Za-z0-9_.-])(?:\.?[A-Za-z0-9_-]+)+\.(?:{_KNOWN_EXTENSIONS})(?![A-Za-z0-9_-])",
    re.IGNORECASE,
)

_SPECIAL_FILENAME_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])"
    r"(?:Dockerfile|Makefile|Jenkinsfile|Procfile|\.gitignore|\.dockerignore|\.gitattributes|\.npmrc|\.nvmrc|\.prettierrc|\.eslintrc)"
    r"(?![A-Za-z0-9_.-])"
)

_UNIX_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_@.-])"
    r"(?=[A-Za-z0-9._~/-]*[A-Za-z])"
    r"(?:(?:~|\.{1,2})?(?:/[A-Za-z0-9._-]+)+/?|[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)+/?)"
)

_WIN_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_])[A-Za-z]:\\(?:[A-Za-z0-9._-]+\\)*[A-Za-z0-9._-]*"
)

_TREE_ENTRY_RE = re.compile(
    r"(?:├──|└──|\|--|`--)\s*([A-Za-z0-9._-]+/?)"
)

_DIR_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_./-])([A-Za-z][A-Za-z0-9._-]{1,}/)(?![A-Za-z0-9_.-])"
)

_HTTP_ENDPOINT_RE = re.compile(
    r"\b(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+/[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]+"
)

_SNAKE_IDENT_RE = re.compile(
    r"(?<![A-Za-z0-9_])_?[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+(?![A-Za-z0-9_])"
)

_CAMEL_IDENT_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:[a-z][a-z0-9]*[A-Z][A-Za-z0-9]*|[A-Z][a-z0-9]+[A-Z][A-Za-z0-9]*)(?![A-Za-z0-9_])"
)

_DOTTED_IDENT_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+(?![A-Za-z0-9_.-])"
)

_VERSION_RE = re.compile(
    r"(?<![A-Za-z0-9_.])v?\d+\.\d+(?:\.\d+)*(?:-[A-Za-z0-9.]+)?(?![A-Za-z0-9_.])"
)

_VERSION_CONSTRAINT_RE = re.compile(
    r"(?:>=|<=|==|!=|~=|>|<)\s*\d+(?:\.\d+)*"
)

_CLI_FLAG_RE = re.compile(
    r"(?<!\S)--[A-Za-z][A-Za-z0-9_-]*"
)

_TECH_PACKAGE_RE = re.compile(
    r"(?<![A-Za-z0-9_-])"
    r"(?:[a-z][a-z0-9]*-(?:genai|settings|dotenv|multipart|merge|react|postcss|animate|cors|jwt|auth|sdk|cli|api|db|orm))"
    r"(?![A-Za-z0-9_-])",
    re.IGNORECASE,
)

_BULLET_LINE_RE = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+(.+)$")


@dataclass
class CriticalManifest:
    identifiers: list[str] = field(default_factory=list)
    requirement_lines: list[str] = field(default_factory=list)


def _is_meaningful_path(candidate: str) -> bool:
    if candidate.startswith(("/", "./", "../", "~/")) or candidate.endswith("/"):
        return True
    if candidate.count("/") >= 2:
        return True
    parts = [p for p in candidate.split("/") if p]
    if len(parts) < 2:
        return False
    return any(
        "." in p or "_" in p or "-" in p or any(ch.isupper() or ch.isdigit() for ch in p)
        for p in parts
    )


def _add_unique(target: list[str], seen: set[str], value: str) -> None:
    cleaned = " ".join(value.strip().split())
    if not cleaned or len(cleaned) < 2:
        return
    if cleaned not in seen:
        seen.add(cleaned)
        target.append(cleaned)


def _prune_subsumed_identifiers(items: list[str]) -> list[str]:
    """Keep the most specific tokens when one extracted token is strictly inside a longer path/endpoint."""
    result: list[str] = []
    for item in items:
        subsumed = False
        for other in items:
            if other == item or len(other) <= len(item):
                continue
            if ("/" in other or "\\" in other or other.startswith(("GET ", "POST ", "PUT ", "PATCH ", "DELETE "))) and item in other:
                subsumed = True
                break
        if not subsumed:
            result.append(item)
    return result


def extract_critical_manifest(
    prompt: str,
    context: str | None = None,
    answers: list[tuple[str, str]] | None = None,
) -> CriticalManifest:
    sources: list[str] = [prompt]
    if context and context.strip():
        sources.append(context.strip())
    if answers:
        for _q, ans in answers:
            cleaned_ans = (ans or "").strip()
            if cleaned_ans and cleaned_ans != "(pominięto)":
                sources.append(cleaned_ans)

    combined = "\n".join(sources)
    identifiers: list[str] = []
    seen_ids: set[str] = set()

    # 1. Extract inline backticked spans before stripping fenced blocks
    text_no_fences = _FENCED_CODE_RE.sub(" ", combined)
    for match in _INLINE_BACKTICK_RE.finditer(text_no_fences):
        _add_unique(identifiers, seen_ids, match.group(1))

    # 2. Extract full URLs and mask them so path regexes do not extract partial URL fragments
    for match in _URL_RE.finditer(text_no_fences):
        _add_unique(identifiers, seen_ids, match.group(0).rstrip(".,;:"))
    working_text = _URL_RE.sub(" ", text_no_fences)

    # 3. Extract HTTP endpoints, file paths, filenames, directory trees, and code symbols
    for match in _HTTP_ENDPOINT_RE.finditer(working_text):
        _add_unique(identifiers, seen_ids, match.group(0))

    for match in _WIN_PATH_RE.finditer(working_text):
        _add_unique(identifiers, seen_ids, match.group(0))

    for match in _UNIX_PATH_RE.finditer(working_text):
        cand = match.group(0)
        if _is_meaningful_path(cand):
            _add_unique(identifiers, seen_ids, cand)

    for match in _TREE_ENTRY_RE.finditer(combined):
        _add_unique(identifiers, seen_ids, match.group(1))

    for match in _DIR_TOKEN_RE.finditer(working_text):
        _add_unique(identifiers, seen_ids, match.group(1))

    for match in _FILENAME_RE.finditer(working_text):
        _add_unique(identifiers, seen_ids, match.group(0))

    for match in _SPECIAL_FILENAME_RE.finditer(working_text):
        _add_unique(identifiers, seen_ids, match.group(0))

    for match in _DOTTED_IDENT_RE.finditer(working_text):
        _add_unique(identifiers, seen_ids, match.group(0))

    for match in _SNAKE_IDENT_RE.finditer(working_text):
        _add_unique(identifiers, seen_ids, match.group(0))

    for match in _CAMEL_IDENT_RE.finditer(working_text):
        _add_unique(identifiers, seen_ids, match.group(0))

    for match in _TECH_PACKAGE_RE.finditer(working_text):
        _add_unique(identifiers, seen_ids, match.group(0))

    for match in _VERSION_CONSTRAINT_RE.finditer(working_text):
        _add_unique(identifiers, seen_ids, match.group(0))

    for match in _VERSION_RE.finditer(working_text):
        _add_unique(identifiers, seen_ids, match.group(0))

    for match in _CLI_FLAG_RE.finditer(working_text):
        _add_unique(identifiers, seen_ids, match.group(0))

    # 4. Extract structured requirement / constraint / acceptance criteria lines
    requirement_lines: list[str] = []
    seen_reqs: set[str] = set()
    for line in combined.splitlines():
        m = _BULLET_LINE_RE.match(line)
        if m:
            req = " ".join(m.group(1).strip().split())
            if len(req) >= 6 and req not in seen_reqs:
                seen_reqs.add(req)
                requirement_lines.append(req)

    return CriticalManifest(
        identifiers=_prune_subsumed_identifiers(identifiers),
        requirement_lines=requirement_lines,
    )


def _identifier_present(text: str, identifier: str) -> bool:
    if identifier in text:
        return True
    normalized_text = " ".join(text.split())
    if identifier in normalized_text:
        return True
    # Allow matching function/method names if user wrote `func()` in backticks and variant wrote `func`
    stripped_call = identifier.removesuffix("()")
    if stripped_call != identifier and len(stripped_call) >= 3 and stripped_call in normalized_text:
        return True
    return False


def find_missing_identifiers(text: str, identifiers: list[str]) -> list[str]:
    return [ident for ident in identifiers if not _identifier_present(text, ident)]


def normalize_three_variants(variants: list[PromptVariantOut]) -> list[PromptVariantOut]:
    by_style: dict[str, PromptVariantOut] = {}
    for variant in variants:
        if variant.style not in by_style and variant.content.strip():
            by_style[variant.style] = variant

    normalized: list[PromptVariantOut] = []
    for style, default_name, default_explanation in CANONICAL_VARIANT_SPECS:
        existing = by_style.get(style)
        if existing is not None:
            normalized.append(
                PromptVariantOut(
                    name=existing.name.strip() or default_name,
                    style=style,  # type: ignore[arg-type]
                    explanation=existing.explanation.strip() or default_explanation,
                    content=existing.content.strip(),
                )
            )
    return normalized


def ensure_variant_completeness(
    variant: PromptVariantOut,
    identifiers: list[str],
) -> PromptVariantOut:
    missing = find_missing_identifiers(variant.content, identifiers)
    if not missing:
        return variant
    preserved_block = "\n".join(f"- {item}" for item in missing)
    updated_content = (
        f"{variant.content.rstrip()}\n\n"
        "Niezmienne elementy i identyfikatory z oryginalnego promptu:\n"
        f"{preserved_block}"
    )
    return PromptVariantOut(
        name=variant.name,
        style=variant.style,
        explanation=variant.explanation,
        content=updated_content,
    )


def ensure_text_completeness(text: str, identifiers: list[str]) -> str:
    missing = find_missing_identifiers(text, identifiers)
    if not missing:
        return text
    preserved_block = "\n".join(f"- {item}" for item in missing)
    return (
        f"{text.rstrip()}\n\n"
        "Niezmienne elementy i identyfikatory z oryginalnego promptu:\n"
        f"{preserved_block}"
    )


def _format_manifest_sections(manifest: CriticalManifest) -> str:
    sections: list[str] = []
    if manifest.identifiers:
        ids_block = "\n".join(f"- `{item}`" for item in manifest.identifiers)
        sections.append(
            "KRYTYCZNE IDENTYFIKATORY I PARAMETRY (100% MUSI WYSTĄPIĆ DOSŁOWNIE W KAŻDYM Z 3 WARIANTÓW):\n"
            f"{ids_block}"
        )
    if manifest.requirement_lines:
        reqs_block = "\n".join(f"- {req}" for req in manifest.requirement_lines)
        sections.append(
            "WYKAZ WYMAGAŃ, OGRANICZEŃ I KRYTERIÓW AKCEPTACJI Z ORYGINAŁU (WSZYSTKIE MUSZĄ ZOSTAĆ ZACHOWANE):\n"
            f"{reqs_block}"
        )
    return "\n\n".join(sections)


def build_generation_prompt(
    prompt: str,
    category: str | None,
    context: str | None,
    answers: list[tuple[str, str]],
    manifest: CriticalManifest,
) -> str:
    answers_block = (
        "\n".join(f"- Pytanie: {q}\n  Odpowiedź: {a or '(pominięto)'}" for q, a in answers)
        if answers
        else "(brak odpowiedzi doprecyzowujących)"
    )
    manifest_block = _format_manifest_sections(manifest)
    manifest_part = f"\n\n{manifest_block}" if manifest_block else ""

    return (
        "Wygeneruj dokładnie 3 ulepszone warianty poniższego promptu po polsku. "
        "Traktuj ORYGINALNY PROMPT jako niezmienną specyfikację i jedyne źródło prawdy.\n\n"
        "ZASADA ZERO UTRATY WYMAGAŃ (OBOWIĄZUJE DLA WSZYSTKICH 3 WARIANTÓW):\n"
        "- Zachowaj WSZYSTKIE nazwy plików, ścieżki, nazwy katalogów, nazwy klas, funkcji, zmiennych, endpointów, "
        "wersje bibliotek, parametry techniczne, ograniczenia projektowe oraz kryteria akceptacji.\n"
        "- ZABRONIONE jest zastępowanie nazw plików/ścieżek ogólnikami typu „odpowiednie pliki” lub skracanie wymagań.\n"
        "- ZABRONIONE jest zmienianie technologii, zakresu zadania lub dopisywanie sprzecznych założeń.\n"
        "- Jeśli fragment jest niejednoznaczny, zachowaj jego oryginalną treść.\n\n"
        "DEFINICJE 3 WARIANTÓW:\n"
        "1) style=krotki, name=Krótki — maksymalnie skondensowana, bezpośrednia specyfikacja (zero zbędnych wstępów i ozdobników), "
        "ale zawierająca 100% plików, ścieżek, identyfikatorów, ograniczeń i kryteriów z oryginału.\n"
        "2) style=rozbudowany, name=Rozbudowany — pełna, profesjonalna struktura z sekcjami: Rola, Kontekst, Cel zadania, "
        "Struktura plików i komponentów, Wymagania techniczne, Ograniczenia, Kryteria akceptacji, Format odpowiedzi.\n"
        "3) style=krok_po_kroku, name=Krok po kroku — numerowana sekwencja kroków realizacyjnych, w której każdy krok "
        "jawnie wskazuje konkretne pliki, ścieżki, klasy, funkcje, wersje i kryteria weryfikacji z oryginału.\n\n"
        "Każdy obiekt w `variants` musi zawierać: `name`, `style`, `explanation` (kiedy użyć tego wariantu) oraz pełny `content`.\n\n"
        f"Kategoria: {category or 'brak'}\n"
        f"Kontekst użytkownika: {context or 'brak'}\n\n"
        "<<<ORIGINAL_PROMPT>>>\n"
        f"{prompt}\n"
        "<<<END_ORIGINAL_PROMPT>>>\n\n"
        f"Odpowiedzi doprecyzowujące:\n{answers_block}"
        f"{manifest_part}"
    )


def build_repair_prompt(
    original_prompt: str,
    category: str | None,
    context: str | None,
    answers: list[tuple[str, str]],
    manifest: CriticalManifest,
    incomplete_variants: list[tuple[PromptVariantOut, list[str]]],
) -> str:
    answers_block = (
        "\n".join(f"- Pytanie: {q}\n  Odpowiedź: {a or '(pominięto)'}" for q, a in answers)
        if answers
        else "(brak odpowiedzi doprecyzowujących)"
    )
    problems_lines: list[str] = []
    for variant, missing in incomplete_variants:
        missing_str = ", ".join(f"`{m}`" for m in missing)
        problems_lines.append(
            f"- Wariant `{variant.style}` ({variant.name}) pominął następujące krytyczne elementy: {missing_str}\n"
            f"  Dotychczasowa treść wariantu `{variant.style}`:\n"
            f"  <<<VARIANT_{variant.style.upper()}>>>\n"
            f"  {variant.content}\n"
            f"  <<<END_VARIANT_{variant.style.upper()}>>>"
        )
    problems_block = "\n\n".join(problems_lines)
    manifest_block = _format_manifest_sections(manifest)

    return (
        "Popraw wygenerowane warianty promptu tak, aby żaden z nich nie pomijał informacji z oryginalnego promptu.\n"
        "Zachowaj styl każdego wariantu (`krotki`, `rozbudowany`, `krok_po_kroku`), ale wkomponuj w ich treść "
        "WSZYSTKIE brakujące nazwy plików, ścieżki, identyfikatory, wersje, ograniczenia i kryteria akceptacji.\n"
        "Zwróć pełny zestaw 3 wariantów (`krotki`, `rozbudowany`, `krok_po_kroku`) zgodny ze schematem.\n\n"
        f"Kategoria: {category or 'brak'}\n"
        f"Kontekst użytkownika: {context or 'brak'}\n\n"
        "<<<ORIGINAL_PROMPT>>>\n"
        f"{original_prompt}\n"
        "<<<END_ORIGINAL_PROMPT>>>\n\n"
        f"Odpowiedzi doprecyzowujące:\n{answers_block}\n\n"
        f"{manifest_block}\n\n"
        "WYKRYTE BRAKI DO UZUPEŁNIENIA:\n"
        f"{problems_block}"
    )


def build_refine_prompt(
    prompt: str,
    action: str,
    instruction: str,
    manifest: CriticalManifest,
) -> str:
    manifest_block = _format_manifest_sections(manifest)
    manifest_part = f"\n\n{manifest_block}" if manifest_block else ""
    return (
        f"Zmodyfikuj poniższy prompt według instrukcji ({action}): {instruction}\n"
        "OBOWIĄZKOWA ZASADA: Nie wolno usunąć ani zmienić żadnej nazwy pliku, ścieżki, nazwy katalogu, "
        "klasy, funkcji, zmiennej, wersji technologii, parametru technicznego, ograniczenia ani kryterium akceptacji.\n"
        "Zwróć wyłącznie pełną poprawioną treść promptu w polu `content`.\n\n"
        "<<<PROMPT_TO_REFINE>>>\n"
        f"{prompt}\n"
        "<<<END_PROMPT_TO_REFINE>>>"
        f"{manifest_part}"
    )